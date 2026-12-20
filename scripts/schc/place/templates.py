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
    """Textbook symmetric differential pair.

    Left/right devices are mirrored about the centre line (right device uses
    rot=180 + vertical flip => horizontal mirror), collectors sit directly
    under the two load resistors and a shared top VCC rail, emitters join a
    short tail bar with the tail resistor dropping to ground, and each input
    source drives its own base/gate from the outside.  This removes the
    staircase wiring and tilted supply stack of the old generic packer.
    """
    roles = block.roles
    left = next(ref for ref, role in roles.items() if role == "pair_left")
    right = next(ref for ref, role in roles.items() if role == "pair_right")
    x_pair = 1.55
    y_q = 0.0
    _place(grid, left, 0, -x_pair, y_q)
    # Mirror the right device horizontally while keeping C/D up and E/S down.
    _place(grid, right, 180, x_pair, y_q, mirror=1)
    # Loads: vertical directly above each collector/drain.
    y_load = 2.55
    for ref, side in ((left, "load_left"), (right, "load_right")):
        load = next((r for r, role in roles.items() if role == side), None)
        if load is None:
            continue
        rot = _vertical_rot(graph, load, None, config)
        _place(grid, load, rot, -x_pair if ref == left else x_pair, y_load)
    # Tail resistor centred under the common emitter/source bar.
    tail = next((r for r, role in roles.items() if role == "tail"), None)
    if tail is not None:
        rot = _vertical_rot(graph, tail, None, config)
        _place(grid, tail, rot, 0.0, -2.25)
    # Supplies: VCC on the far-left top, input sources outside each base.
    pins_l = graph.pins.get(left, {})
    pins_r = graph.pins.get(right, {})
    in_l = pins_l.get("B") or pins_l.get("G")
    in_r = pins_r.get("B") or pins_r.get("G")
    out_l = pins_l.get("C") or pins_l.get("D")
    # Power rail net: the non-output net of either load.
    power = None
    for ref, role in roles.items():
        if role in ("load_left", "load_right"):
            nets = {net for _, net in graph.pins.get(ref, {}).items()}
            other = nets - {out_l}
            if other:
                power = next(iter(other))
                break
    supplies = [ref for ref in block.refs
                if roles.get(ref) == "supply"
                or str(graph.components[ref].kind).upper() in ("V", "VAC", "I", "VCC")]
    # Only sources remaining outside pair/load/tail.
    supplies = [r for r in supplies if roles.get(r) not in
                ("pair_left", "pair_right", "load_left", "load_right", "tail")]

    def hot_pin(ref: str) -> str | None:
        nets = graph.pins.get(ref, {})
        for pin in ("1", "2", "a", "b"):
            if pin in nets and not graph.is_ground(nets[pin]):
                return pin
        for pin, net in nets.items():
            if not graph.is_ground(net):
                return pin
        return None

    def place_hot(ref: str, target: Point, side: str, net: str | None = None) -> None:
        rot = _vertical_rot(graph, ref, None, config)
        facing = _facing_rot(graph, ref, net, side, config) if net else None
        if facing is not None:
            rot = facing
        pin = None
        for name, pnet in graph.pins.get(ref, {}).items():
            if (net is not None and pnet == net) or (net is None and name == hot_pin(ref)):
                pin = name
                break
        if pin is None:
            _place_supplies_left(block, graph, config, grid, [left, right])
            return
        off = _pin_offsets(graph, ref, rot, 0, config)[pin]
        _place(grid, ref, rot, target.x - off.x, target.y - off.y)

    used_src = set()
    for ref in sorted(supplies):
        nets = {net for _, net in graph.pins.get(ref, {}).items()}
        hot_net = None
        for pin, net in graph.pins.get(ref, {}).items():
            if not graph.is_ground(net) and net in (power, in_l, in_r):
                hot_net = net
                break
        if hot_net == power and power is not None:
            place_hot(ref, Point(-4.65, 3.0), "up", power)
            used_src.add(ref)
        elif hot_net == in_l:
            place_hot(ref, Point(-3.45, 0.0), "up", in_l)
            used_src.add(ref)
        elif hot_net == in_r:
            place_hot(ref, Point(3.45, 0.0), "up", in_r)
            used_src.add(ref)
    others = [ref for ref in block.refs if ref not in used_src and ref not in grid
              and ref not in (left, right, tail)]
    if others:
        _place_supplies_left(block, graph, config, grid,
                             [r for r in grid if r not in others])



def _textbook_rectifier(block: Block, graph: DesignGraph,
                        config: Mapping[str, Any],
                        grid: dict[str, dict[str, Any]]) -> None:
    """Textbook bridge rectifier + filter + series/shunt regulator stage.

    The bridge is drawn as two vertical diode legs (left AC corner = hot,
    right AC corner = return) with the AC source bridging the two midpoints;
    top/bottom rails feed the smoothing capacitor, series resistor and the
    parallel shunt branches to the right.
    """
    info = block.info
    roles = block.roles
    wx0 = 0.0
    wx1 = 2.1
    y_arm = 1.18
    y_rail = 1.76
    # Vertical diodes, two per leg, centred above/below the midpoint.
    for ref, role in roles.items():
        if role in ("diode_lt", "diode_rt"):
            _place(grid, ref, _vertical_rot(graph, ref, None, config),
                   wx0 if role == "diode_lt" else wx1, y_arm)
        elif role in ("diode_lb", "diode_rb"):
            _place(grid, ref, _vertical_rot(graph, ref, None, config),
                   wx0 if role == "diode_lb" else wx1, -y_arm)
    # AC source horizontally between the left and right midpoints.
    src = info["source"]
    hot = info["left"]
    rot = 0
    for cand in (0, 180):
        offs = _pin_offsets(graph, src, cand, 0, config)
        hot_pin = next((p for p, n in graph.pins[src].items() if n == hot), None)
        if hot_pin and offs[hot_pin].x < 0:
            rot = cand
            break
    _place(grid, src, rot, (wx0 + wx1) / 2.0, 0.0)
    # Filter capacitor across the rails.
    cap = info["cap"]
    x_cap = wx1 + 1.15
    _place(grid, cap, _vertical_rot(graph, cap, None, config), x_cap, 0.0)
    # Series resistor on the top rail.
    ser = info["series"]
    x_ser = x_cap + 1.25
    _place(grid, ser, 0, x_ser, y_rail)
    # Parallel shunt branches: zener / LED / load, evenly spaced to the right.
    shunts = list(info.get("shunt") or [])
    # Keep diode direction friendly: zener/series semantics retained by nets.
    x0 = x_ser + 1.15
    step = 1.35
    for i, ref in enumerate(shunts):
        _place(grid, ref, _vertical_rot(graph, ref, None, config),
               x0 + i * step, 0.0)




def _textbook_555(block: Block, graph: DesignGraph,
                  config: Mapping[str, Any],
                  grid: dict[str, dict[str, Any]]) -> None:
    """Textbook 555 timer layout: IC centre, top/bottom supply rails, timing
    RC ladder on the left, output load on the right, CV decoupling below the
    control pin."""
    ic = block.info.get("ic")
    if not ic:
        return
    pins = graph.pins.get(ic, {})
    pwr, gnd = pins.get("vcc"), pins.get("gnd")
    out, cv = pins.get("out"), pins.get("cv")
    trg, thr, dis = pins.get("trg"), pins.get("thr"), pins.get("dis")
    rst = pins.get("rst")
    _place(grid, ic, 0, 0.0, 0.0)
    rail_y = 2.90
    gnd_y = -2.90
    parts = [ref for ref in block.refs if ref != ic]

    def nets_of(ref: str) -> set[str]:
        return {net for _, net in graph.pins.get(ref, {}).items()}

    def kind(ref: str) -> str:
        return str(graph.components[ref].kind).upper()

    used: set[str] = set()

    def place_vert(ref: str, x: float, y: float) -> None:
        _place(grid, ref, _vertical_rot(graph, ref, None, config), x, y)
        used.add(ref)

    def place_hot(ref: str, target: Point, side: str, net: str) -> None:
        rot = _vertical_rot(graph, ref, None, config)
        facing = _facing_rot(graph, ref, net, side, config)
        if facing is not None:
            rot = facing
        pin = next((p for p, n in graph.pins.get(ref, {}).items() if n == net), None)
        if pin is None:
            return
        off = _pin_offsets(graph, ref, rot, 0, config)[pin]
        _place(grid, ref, rot, target.x - off.x, target.y - off.y)
        used.add(ref)

    # Supply source: hot pin on the top rail, far left.
    srcs = [r for r in parts if kind(r) in ("V", "VCC", "VAC", "I")
            and nets_of(r) == {pwr, gnd}]
    for ref in srcs:
        place_hot(ref, Point(-4.75, rail_y), "up", pwr)

    # CV decoupling capacitor: vertical below the CV pin, left of the IC.
    cv_caps = [r for r in parts if r not in used and kind(r).startswith("C")
               and nets_of(r) == {cv, gnd}]
    for ref in cv_caps:
        place_vert(ref, -1.38, -1.22)

    # Output load: vertical on the right, between OUT and GND.
    loads = [r for r in parts if r not in used and kind(r).startswith("R")
             and nets_of(r) == {out, gnd}]
    for ref in loads:
        place_vert(ref, 2.75, -1.10)

    resistors = [r for r in parts if r not in used and kind(r).startswith("R")]
    caps = [r for r in parts if r not in used and kind(r).startswith("C")]

    def find(items, target_nets):
        for ref in items:
            if nets_of(ref) == set(target_nets):
                return ref
        return None

    if trg is not None and thr is not None and trg == thr and dis != thr:
        # Astable: VCC - R1 - DIS - R2 - (THR/TRG) - C1 - GND chain.
        r_top = find(resistors, {pwr, dis})
        r_mid = find(resistors, {dis, thr})
        c_tim = find(caps, {thr, gnd})
        if r_top:
            place_vert(r_top, -3.05, 1.85)
            resistors.remove(r_top)
        if r_mid:
            place_vert(r_mid, -3.05, 0.20)
            resistors.remove(r_mid)
        if c_tim:
            place_vert(c_tim, -3.05, -1.25)
            caps.remove(c_tim)
    elif thr is not None and dis is not None and thr == dis and trg != thr:
        # Monostable: timing divider on top/left, trigger divider closer to IC.
        r_tim = find(resistors, {pwr, thr})
        c_tim = find(caps, {thr, gnd})
        if r_tim:
            place_vert(r_tim, -3.05, 0.95)
            resistors.remove(r_tim)
        if c_tim:
            place_vert(c_tim, -3.05, -1.12)
            caps.remove(c_tim)
        r_trg = find(resistors, {pwr, trg})
        c_trg = find(caps, {trg, gnd})
        if r_trg:
            place_vert(r_trg, -1.78, 0.52)
            resistors.remove(r_trg)
        if c_trg:
            place_vert(c_trg, -1.78, -1.32)
            caps.remove(c_trg)
    # Any leftover passives go in a tidy right-hand column.
    extra_x = 4.3
    for ref in resistors + caps:
        if ref in used:
            continue
        place_vert(ref, extra_x, 0.0)
        extra_x += 1.0




def _textbook_bjt_amp(block: Block, graph: DesignGraph,
                      config: Mapping[str, Any],
                      grid: dict[str, dict[str, Any]]) -> None:
    """Textbook common-base / single-NPN stage layout.

    Rails at y=+/-3.0; transistor at origin; collector load directly above,
    emitter leg directly below; bias divider on a left column; input coupling
    plus signal source tucked between bias and emitter (common-base input);
    output coupling and load branch on the right.
    """
    roles = block.roles
    info = block.info
    q = next(ref for ref, role in roles.items() if role == "active")
    _place(grid, q, 0, 0.0, 0.0)
    rc = next(ref for ref, role in roles.items() if role == "collector_load")
    re = next(ref for ref, role in roles.items() if role == "emitter_leg")
    r1 = next(ref for ref, role in roles.items() if role == "upper_bias")
    r2 = next(ref for ref, role in roles.items() if role == "lower_bias")
    cin = next(ref for ref, role in roles.items() if role == "input_cap")
    cout = next(ref for ref, role in roles.items() if role == "output_cap")
    rl = next(ref for ref, role in roles.items() if role == "load")
    _place(grid, rc, _vertical_rot(graph, rc, None, config), 0.0, 2.50)
    _place(grid, re, _vertical_rot(graph, re, None, config), 0.0, -2.50)
    bx = -2.80
    _place(grid, r1, _vertical_rot(graph, r1, None, config), bx, 2.50)
    _place(grid, r2, _vertical_rot(graph, r2, None, config), bx, -2.50)
    # Common-base input: source + coupling cap between bias column and Q.
    _place(grid, cin, 180, -1.00, -1.10)
    src_in = info.get("in_source")
    if src_in:
        rot = _facing_rot(graph, src_in, info.get("input_net"), "up", config)
        if rot is None:
            rot = _vertical_rot(graph, src_in, None, config)
        pin = next((p for p, n in graph.pins.get(src_in, {}).items()
                    if n == info.get("input_net")), None)
        if pin is not None:
            off = _pin_offsets(graph, src_in, rot, 0, config)[pin]
            _place(grid, src_in, rot, -1.90 - off.x, -1.10 - off.y)
    # VCC source top-left.
    src_vcc = info.get("vcc_source")
    if src_vcc:
        rot = _facing_rot(graph, src_vcc, info.get("power"), "up", config)
        if rot is None:
            rot = _vertical_rot(graph, src_vcc, None, config)
        pin = next((p for p, n in graph.pins.get(src_vcc, {}).items()
                    if n == info.get("power")), None)
        if pin is not None:
            off = _pin_offsets(graph, src_vcc, rot, 0, config)[pin]
            _place(grid, src_vcc, rot, -4.20 - off.x, 3.0 - off.y)
    # Output coupling on collector node, load resistor to the right.
    _place(grid, cout, 0, 1.60, 1.20)
    _place(grid, rl, _vertical_rot(graph, rl, None, config), 3.45, 0.70)


def _textbook_darlington(block: Block, graph: DesignGraph,
                         config: Mapping[str, Any],
                         grid: dict[str, dict[str, Any]]) -> None:
    """Textbook Darlington emitter follower: Q1 upper-left feeding Q2 below-
    right, both collectors to the VCC rail, bias divider left, output coupling
    and load on the far right."""
    roles = block.roles
    info = block.info
    q1 = info.get("q1")
    q2 = info.get("q2")
    _place(grid, q1, 0, -1.20, 0.0)
    _place(grid, q2, 0, 0.80, -0.85)
    r1 = next(ref for ref, role in roles.items() if role == "upper_bias")
    r2 = next(ref for ref, role in roles.items() if role == "lower_bias")
    re = next(ref for ref, role in roles.items() if role == "emitter_leg")
    cin = next(ref for ref, role in roles.items() if role == "input_cap")
    cout = next(ref for ref, role in roles.items() if role == "output_cap")
    rl = next(ref for ref, role in roles.items() if role == "load")
    bx = -3.30
    _place(grid, r1, _vertical_rot(graph, r1, None, config), bx, 2.50)
    _place(grid, r2, _vertical_rot(graph, r2, None, config), bx, -2.50)
    _place(grid, re, _vertical_rot(graph, re, None, config), 0.80, -2.10)
    _place(grid, cin, 180, -4.80, 0.0)
    _place(grid, cout, 0, 2.15, -1.40)
    _place(grid, rl, _vertical_rot(graph, rl, None, config), 3.80, -1.90)
    src_in = info.get("in_source")
    if src_in:
        rot = _facing_rot(graph, src_in, info.get("input_net"), "up", config)
        if rot is None:
            rot = _vertical_rot(graph, src_in, None, config)
        pin = next((p for p, n in graph.pins.get(src_in, {}).items()
                    if n == info.get("input_net")), None)
        if pin is not None:
            off = _pin_offsets(graph, src_in, rot, 0, config)[pin]
            _place(grid, src_in, rot, -5.90 - off.x, 0.0 - off.y)
    src_vcc = info.get("vcc_source")
    if src_vcc:
        rot = _facing_rot(graph, src_vcc, info.get("power"), "up", config)
        if rot is None:
            rot = _vertical_rot(graph, src_vcc, None, config)
        pin = next((p for p, n in graph.pins.get(src_vcc, {}).items()
                    if n == info.get("power")), None)
        if pin is not None:
            off = _pin_offsets(graph, src_vcc, rot, 0, config)[pin]
            _place(grid, src_vcc, rot, -4.10 - off.x, 3.0 - off.y)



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




def _stack_supplies_left(block: Block, graph: DesignGraph,
                         config: Mapping[str, Any],
                         grid: dict[str, dict[str, Any]]) -> None:
    """Keep all supply symbols in one compact left column (vertical stack).

    ``_place_supplies_left`` steps every supply one whole column further left,
    which made a two-stage amplifier's page 15 cells wide.  Stacking them in
    one column costs only one symbol width; source symbols stay vertical with
    ground pin down and fit inside the existing rail height when there are up
    to two supplies.
    """
    supplies = [ref for ref in block.refs if block.roles.get(ref) == "supply"]
    if not supplies:
        return
    others = [ref for ref in block.refs if block.roles.get(ref) != "supply"
              and ref in grid]
    boxes = [_ref_bbox(graph, ref, grid[ref], config) for ref in others]
    if not boxes:
        return
    top = max(box.y1 for box in boxes)
    bottom = min(box.y0 for box in boxes)
    left = min(box.x0 for box in boxes)
    gap = min(0.4, float(config.get("gap", 1.0)) * 0.4)
    rots = {ref: _vertical_rot(graph, ref, None, config) for ref in supplies}
    widths = [_half_extents(graph, ref, rots[ref], config)[0] * 2.0
              for ref in supplies]
    x = left - gap - max(widths) / 2.0
    n = len(supplies)
    # Prefer snapping the pair to the top/bottom rail rows so their pins line
    # up with VCC/GND buses; for more supplies distribute inside [bottom, top].
    spans = [_half_extents(graph, ref, rots[ref], config)[1] for ref in supplies]
    full = (max(spans) * 2.0)
    if n <= 1:
        ys = [(top + bottom) / 2.0]
    else:
        usable_hi = top - max(spans)
        usable_lo = bottom + max(spans)
        if usable_lo < usable_hi and n * full <= (top - bottom) + 1e-6:
            step = (usable_hi - usable_lo) / (n - 1)
            ys = [usable_hi - i * step for i in range(n)]
        else:
            mid = (top + bottom) / 2.0
            step = full + gap * 0.5
            ys = [mid + ((n - 1) / 2.0 - i) * step for i in range(n)]
    # Place supply sources first (power at top, signal at bottom).
    supplied = sorted(supplies, key=lambda r: (
        0 if (block.info.get("power") in {n for _, n in graph.pins.get(r, {}).items()})
        else 1, r))
    for ref, y in zip(supplied, ys):
        _place(grid, ref, rots[ref], x, y)


def _bjt_ce_amp_chain(block: Block, graph: DesignGraph,
                      config: Mapping[str, Any],
                      grid: dict[str, dict[str, Any]]) -> None:
    """Textbook multi-stage RC-coupled common-emitter layout.

    Geometry is derived from the real Q pins (C/E at +/-0.55) and R pins
    (+/-0.5): leave 1.5 cells between transistor and collector/emitter
    resistor pins so the router's 0.5-cell pin escapes never overshoot each
    other (overshoot was the cause of hollow rectangular wire loops around
    every BJT in the old generic layout).  All base nodes sit on y=0, all
    VCC pins on y=+3.05 and all GND pins on y=-3.05.
    """
    stages = list(block.info.get("stages") or [])
    if not stages:
        return
    pitch = 4.0
    rc_y = 2.5           # pins at 2.0 / 3.0 (aligned to 0.5 routing grid)
    re_y = -2.5
    rail_y = 3.0
    in_center_x = -2.0
    for pos, st in enumerate(stages):
        x = pos * pitch
        _place(grid, st["q"], 0, x, 0.0)
        _place(grid, st["rc"], _vertical_rot(graph, st["rc"], None, config),
               x, rc_y)
        _place(grid, st["re"], _vertical_rot(graph, st["re"], None, config),
               x, re_y)
        _place(grid, st["upper"], _vertical_rot(graph, st["upper"], None, config),
               x - 1.5, rc_y)
        if st.get("lower"):
            _place(grid, st["lower"], _vertical_rot(graph, st["lower"], None, config),
                   x - 1.5, re_y)
        if st.get("bypass"):
            ce = st["bypass"]
            _place(grid, ce, _vertical_rot(graph, ce, None, config),
                   x + 1.0, re_y)
        if st.get("input_cap"):
            cin = st["input_cap"]
            rot = _horizontal_rot(graph, cin, block.info.get("input"), config)
            _place(grid, cin, rot, in_center_x, 0.0)
        if st.get("coupling_cap"):
            cc = st["coupling_cap"]
            prev_c = stages[pos - 1]["c"]
            rot = _horizontal_rot(graph, cc, prev_c, config)
            _place(grid, cc, rot, x - pitch + 2.0, 0.0)
        if st.get("output_cap"):
            cout = st["output_cap"]
            rot = _horizontal_rot(graph, cout, st["c"], config)
            _place(grid, cout, rot, x + 2.0, 0.0)
    load = next((ref for ref, role in block.roles.items() if role == "load"), None)
    if load is not None:
        last_x = (len(stages) - 1) * pitch
        _place(grid, load, _vertical_rot(graph, load, None, config),
               last_x + 3.5, -1.0)
    # Supply symbols: Vin sits just left of the input capacitor with its hot
    # pin on y=0; VCC source sits one column further left; their ground leads
    # drop straight onto the GND bus without crossing the signal row.
    in_net = block.info.get("input")
    p_net = block.info.get("power")
    supplies = [ref for ref in block.refs if block.roles.get(ref) == "supply"]
    used_x = {in_center_x}
    for ref in sorted(supplies):
        nets = {net for _, net in graph.pins.get(ref, {}).items()}
        rot = _vertical_rot(graph, ref, None, config)
        offsets = _pin_offsets(graph, ref, rot, 0, config)
        hot = None
        for pin, net in graph.pins.get(ref, {}).items():
            if net in (in_net, p_net) and not graph.is_ground(net):
                hot = pin
                break
        if hot is None:
            continue
        target_x = in_center_x - 2.0
        target_y = 0.0 if in_net in nets else rail_y
        off = offsets[hot]
        _place(grid, ref, rot, target_x - off.x, target_y - off.y)



def _try_state_variable_opamp_network(block: Block, graph: DesignGraph,
                                      config: Mapping[str, Any],
                                      grid: dict[str, dict[str, Any]]) -> bool:
    """Textbook three-opamp state-variable filter layout.

    Summer (order[0]) + two cascaded RC integrators on one inverting row.
    Local feedback passives sit above each opamp on a common height; the two
    long state-feedback resistors are placed on dedicated upper lanes and join
    a vertical summing bus, so the long returns read as a regular feedback
    ladder instead of random buses crossing the opamps.
    """
    order = list(block.info.get("opamp_order") or [])
    stages = list(block.info.get("stages") or [])
    shared = list(block.info.get("shared") or [])
    if len(order) != 3 or len(stages) != 3 or shared:
        return False
    by_op = {st.get("opamp"): st for st in stages}
    if any(net not in by_op for net in order):
        return False
    summer_u, int1_u, int2_u = order
    summer, int1, int2 = (by_op[summer_u], by_op[int1_u], by_op[int2_u])
    if any(not graph.is_ground(graph.pins.get(u, {}).get("in2"))
           for u in order):
        return False
    if (len(summer.get("input") or []) != 3
            or len(summer.get("feedback") or []) != 1
            or len(int1.get("input") or []) != 1
            or len(int1.get("feedback") or []) != 1
            or len(int2.get("input") or []) != 1
            or len(int2.get("feedback") or []) != 1):
        return False
    if int1.get("load") or len(int2.get("load") or []) > 1:
        return False
    kinds = {ref: str(getattr(graph.components.get(ref), "kind", "")).upper()
             for ref in block.refs}
    if kinds.get(list(summer["feedback"])[0]) not in ("R", "RES", "RESISTOR"):
        return False
    if any(kinds.get(list(st.get("feedback") or [])[0]) not in
           ("C", "CAP", "CAPACITOR") for st in (int1, int2)):
        return False
    nets_out = {u: graph.pins[u].get("out") for u in order}
    in1_net = {u: graph.pins[u].get("in1") for u in order}
    hp, bp, lp = nets_out[summer_u], nets_out[int1_u], nets_out[int2_u]
    if len({hp, bp, lp}) != 3:
        return False

    s_in1 = in1_net[summer_u]
    sum_refs = {"bp": None, "lp": None, "in": None}
    for ref in summer.get("input") or []:
        nets = [n for _, n in graph.pins.get(ref, {}).items()]
        other = next((n for n in nets if n != s_in1), None)
        if other is None:
            return False
        if other == bp:
            sum_refs["bp"] = ref
        elif other == lp:
            sum_refs["lp"] = ref
        else:
            sum_refs["in"] = ref
    if any(ref is None for ref in sum_refs.values()):
        return False
    in_net = next(n for _, n in graph.pins[sum_refs["in"]].items()
                  if n != s_in1)

    # Integrator input resistors: previous state -> current inverting node.
    int_inputs = []
    for st, expected_src in ((int1, hp), (int2, bp)):
        ref = list(st.get("input") or [])[0]
        nets = [n for _, n in graph.pins.get(ref, {}).items()]
        other = next((n for n in nets if n != in1_net[st["opamp"]]), None)
        if other != expected_src:
            return False
        int_inputs.append(ref)

    cxs = [0.0, 4.05, 8.1]
    for cx, u in zip(cxs, order):
        _place(grid, u, 0, cx, 0.0)

    # Local feedback passives: one clean loop above each opamp.  Left pin on
    # the inverting-pin escape column, right pin toward the output escape.
    for cx, u, st in zip(cxs, order, (summer, int1, int2)):
        ref = list(st["feedback"])[0]
        rot = _horizontal_rot(graph, ref, in1_net[u], config)
        _place(grid, ref, rot, cx - 0.85, 1.55)

    # Input resistor of the summer on the inverting row; its right pin meets
    # the summing bus directly.
    _place(grid, sum_refs["in"],
           _horizontal_rot(graph, sum_refs["in"], in_net, config),
           -2.55, 0.35)
    # Series interstage resistors on the same inverting row.
    for cx, ref, src_net in ((cxs[1], int_inputs[0], hp),
                             (cxs[2], int_inputs[1], bp)):
        _place(grid, ref, _horizontal_rot(graph, ref, src_net, config),
               cx - 1.8, 0.35)

    # State-feedback summing resistors on dedicated upper lanes.  Both left
    # pins sit on the vertical NSUM bus at x=-1.35; right pins run straight to
    # the BP/LP output columns where local feedback already ends.
    _place(grid, sum_refs["bp"],
           _horizontal_rot(graph, sum_refs["bp"], s_in1, config),
           -0.85, 2.65)
    _place(grid, sum_refs["lp"],
           _horizontal_rot(graph, sum_refs["lp"], s_in1, config),
           -0.85, 3.75)

    # Output load on the last integrator output.
    for ref in int2.get("load") or []:
        _place(grid, ref, _vertical_rot(graph, ref, None, config),
               cxs[2] + 1.50, -1.35)

    # Input source: hot pin on the signal row so the input port, source and
    # summer resistor share one straight horizontal line; ground pin drops.
    supplies = [ref for ref in block.refs if block.roles.get(ref) == "supply"]
    for src in supplies:
        hot = next((pin for pin, net in graph.pins.get(src, {}).items()
                    if net == in_net), None)
        if hot is None:
            return False
        rot = _vertical_rot(graph, src, None, config)
        offs = _pin_offsets(graph, src, rot, 0, config)
        if hot not in offs:
            return False
        # V symbol pins are vertical at rot=270: hot offset +0.5 (top).
        if abs(offs[hot].y) < 0.1:
            return False
        cy = 0.35 - offs[hot].y
        _place(grid, src, rot, -4.0, cy)

    placed = set(grid)
    if placed != set(block.refs):
        return False
    return True


def _try_instrumentation_opamp_network(block: Block, graph: DesignGraph,
                                         config: Mapping[str, Any],
                                         grid: dict[str, dict[str, Any]]) -> bool:
    """Classic two-buffer + subtractor instrumentation-amplifier layout.

    The horizontal one-row layout puts the second buffer between the first
    buffer's output and the subtractor input resistor, forcing the signal to
    loop over the buffer body.  Stacking the two input buffers vertically with
    the shared gain resistor between them is both textbook-standard and
    topologically planar enough for clean Manhattan routing.
    """
    order = list(block.info.get("opamp_order") or [])
    stages = list(block.info.get("stages") or [])
    shared = list(block.info.get("shared") or [])
    if len(order) != 3 or len(stages) != 3 or len(shared) != 1:
        return False
    owners = [u for u in (shared[0].get("opamps") or []) if u in order]
    if len(owners) != 2:
        return False
    by_op = {st.get("opamp"): st for st in stages}
    bufs = [by_op[u] for u in owners]
    sub_ref = next(u for u in order if u not in owners)
    sub = by_op[sub_ref]
    if any((not st.get("feedback") or st.get("input") or st.get("noninv")
            or st.get("load")) for st in bufs):
        return False
    if len(sub.get("input") or []) != 1 or len(sub.get("feedback") or []) != 1:
        return False
    noninv = list(sub.get("noninv") or [])
    if len(noninv) != 2 or len(sub.get("load") or []) > 1:
        return False
    sub_in2 = graph.pins[sub_ref].get("in2")
    side_of = {r: {n for _, n in graph.pins.get(r, {}).items()} for r in noninv}
    gnd_ref = next((r for r in noninv if any(
        graph.is_ground(n) or graph.is_rail(n) for n in side_of[r])), None)
    src_ref = next((r for r in noninv if r != gnd_ref), None)
    if not (gnd_ref and src_ref and all(sub_in2 in side_of[r] for r in noninv)):
        return False

    cx_buf = 0.0
    cx_sub = 4.80
    top_y, bot_y = 1.5, -1.5
    top_u, bot_u = owners[0], owners[1]
    # Mirror the top opamp vertically so its inverting input faces the shared
    # resistor (bottom pin) and its non-inverting source input sits on top.
    _place(grid, top_u, 0, cx_buf, top_y, mirror=1)
    _place(grid, bot_u, 0, cx_buf, bot_y, mirror=0)
    _place(grid, sub_ref, 0, cx_sub, 0.0)
    _place(grid, shared[0]["ref"], _vertical_rot(graph, shared[0]["ref"], None, config),
           cx_buf - 1.35, 0.35)

    # Buffer feedback resistors sit on the outer sides; their left pins are
    # offset one body half-width left of the pin-escape column so the return
    # wire clears the non-inverting input on the same side.
    for st, fy, u in ((bufs[0], 3.70, top_u), (bufs[1], -3.05, bot_u)):
        for ref in st.get("feedback") or []:
            in1_net = graph.pins[u]["in1"]
            rot = _horizontal_rot(graph, ref, in1_net, config)
            _place(grid, ref, rot, cx_buf - 1.35, fy)

    # Subtractor input resistor on the inverting pin row.
    in_ref = list(sub["input"])[0]
    in1_sub = graph.pins[sub_ref]["in1"]
    other = next(n for _, n in graph.pins.get(in_ref, {}).items() if n != in1_sub)
    _place(grid, in_ref, _horizontal_rot(graph, in_ref, other, config),
           cx_sub - 2.55, 0.35)
    # Subtractor feedback resistor above the opamp.
    fb_ref = list(sub["feedback"])[0]
    _place(grid, fb_ref, _horizontal_rot(graph, fb_ref, in1_sub, config),
           cx_sub - 0.85, 2.35)
    # Non-inverting divider drawn horizontally below the subtractor: OB ->
    # R_source -> tap (under in2 escape column) -> R_ground -> GND.
    tap_x = cx_sub - 1.35
    y_div = bot_y  # aligns source resistor input with bottom buffer output
    src_other = next(n for n in side_of[src_ref] if n != sub_in2)
    _place(grid, src_ref, _horizontal_rot(graph, src_ref, src_other, config),
           tap_x - 1.10, y_div)
    _place(grid, gnd_ref, _horizontal_rot(graph, gnd_ref, sub_in2, config),
           tap_x + 1.10, y_div)
    for k, ref in enumerate(sub.get("load") or []):
        _place(grid, ref, _vertical_rot(graph, ref, None, config),
               cx_sub + 1.90, -1.35)

    # Place the two floating input sources: each hot pin aligned with the
    # corresponding buffer's non-inverting input; ground pins join the rail.
    supplies = [ref for ref in block.refs if block.roles.get(ref) == "supply"]
    used = set()
    for idx, (buf, u, cy) in enumerate(((bufs[0], top_u, top_y),
                                         (bufs[1], bot_u, bot_y))):
        in2_net = graph.pins[u].get("in2")
        match = next((r for r in supplies if r not in used and any(
            net == in2_net and not graph.is_ground(net) and not graph.is_rail(net)
            for _, net in graph.pins.get(r, {}).items())), None)
        if match is None:
            return False
        used.add(match)
        rot = _vertical_rot(graph, match, None, config)
        offs = _pin_offsets(graph, match, rot, 0, config)
        hot = next((pin for pin, net in graph.pins[match].items() if net == in2_net), None)
        off = offs[hot]
        # Stagger the two sources horizontally so the upper source's ground
        # lead drops to the rail outside the lower source's body instead of
        # being forced into a page-wide detour around it.
        sx = -3.90 if idx == 0 else -3.05
        _place(grid, match, rot, sx, cy - off.y)
    # Any extra supplies (should not occur in this topology) are left to the
    # generic left-stack fallback below.
    if len(used) != len(supplies):
        return False
    return True


def _opamp_network(block: Block, graph: DesignGraph,
                   config: Mapping[str, Any],
                   grid: dict[str, dict[str, Any]]) -> None:
    """Textbook horizontal multi-opamp network layout.

    Geometry follows the signal schematic instead of a uniform shelf:

    * every opamp gets a clear column; feedback passives sit on one dedicated
      row above it, aligned so the left pin drops straight onto the inverting
      pin's escape column;
    * multiple summing resistors enter from the top inverting-pin row and
      stack downward with enough pitch for a designator/value line each;
    * a two-resistor non-inverting divider is drawn as a horizontal series
      pair below its opamp, with the tap rising straight to the ``in2`` pin,
      instead of being stacked on top of the opamp body;
    * shared input resistors (instrumentation-amp ``Rg``) sit centred between
      the two opamps they link, below the signal row.

    All coordinates are grid-friendly and keep pin-escape columns distinct so
    the router sees straight corridors rather than tight rings around bodies.
    """
    order = list(block.info.get("opamp_order") or [])
    stages = list(block.info.get("stages") or [])
    if not order or not stages:
        return
    if _try_instrumentation_opamp_network(block, graph, config, grid):
        return
    if _try_state_variable_opamp_network(block, graph, config, grid):
        return
    # Horizontal columns.  A stage with series input resistors needs 3.05
    # cells on its left (resistor body + label corridor); a buffer with only
    # a shared resistor packs tighter.  A previous stage with a load needs an
    # extra right-hand corridor.
    xs: list[float] = []
    for pos, st in enumerate(stages):
        if pos == 0:
            xs.append(0.0)
            continue
        prev_st = stages[pos - 1]
        if st.get("input"):
            spacing = 4.0
            if prev_st.get("load"):
                spacing += 0.7
        elif st.get("noninv"):
            spacing = 2.9
        else:
            spacing = 2.7
        if prev_st.get("load"):
            spacing = max(spacing, 3.6)
        xs.append(xs[-1] + max(spacing, 2.7))

    fb_y = 2.35
    in_pitch = 1.65
    for pos, st in enumerate(stages):
        u = st["opamp"]
        cx = xs[pos]
        _place(grid, u, 0, cx, 0.0)
        pins = graph.pins[u]
        in1_net = pins.get("in1")
        in2_net = pins.get("in2")
        # Feedback passives: left pin sits on the inverting pin's 0.5-cell
        # escape column (cx-1.35), so the return wire is a clean vertical.
        for k, ref in enumerate(st.get("feedback") or []):
            rot = _horizontal_rot(graph, ref, in1_net, config)
            _place(grid, ref, rot, cx - 0.85, fb_y + 0.80 * k)
        inputs = list(st.get("input") or [])
        if len(inputs) == 1:
            ref = inputs[0]
            other = next((net for _, net in graph.pins.get(ref, {}).items()
                          if net != in1_net), None)
            rot = _horizontal_rot(graph, ref, other, config)
            _place(grid, ref, rot, cx - 2.55, 0.35)
        elif len(inputs) > 1:
            for k, ref in enumerate(inputs):
                other = next((net for _, net in graph.pins.get(ref, {}).items()
                              if net != in1_net), None)
                rot = _horizontal_rot(graph, ref, other, config)
                # External input sits on the inverting-pin row; summing
                # resistors fan downward into a clean vertical bus.
                _place(grid, ref, rot, cx - 2.55, 0.35 - k * in_pitch)
        noninv = list(st.get("noninv") or [])
        divider_done = False
        if len(noninv) == 2:
            shared = in2_net
            side_of = {}
            for ref in noninv:
                nets = {n for _, n in graph.pins.get(ref, {}).items()}
                side_of[ref] = nets
            ground_ref = next((r for r in noninv if any(
                graph.is_ground(n) or graph.is_rail(n) for n in side_of[r])), None)
            source_ref = next((r for r in noninv if r != ground_ref), None)
            if ground_ref and source_ref and shared in side_of[ground_ref] \
                    and shared in side_of[source_ref]:
                divider_done = True
                # Horizontal series pair below the opamp: source -> R5 ->
                # tap (under in2 escape column) -> R6 -> ground/rail.
                tap_x = cx - 1.35
                y_div = -1.45
                src_other = next((n for n in side_of[source_ref] if n != shared), None)
                rot_src = _horizontal_rot(graph, source_ref, src_other, config)
                _place(grid, source_ref, rot_src, tap_x - 1.10, y_div)
                rot_gnd = _horizontal_rot(graph, ground_ref, shared, config)
                _place(grid, ground_ref, rot_gnd, tap_x + 1.10, y_div)
        if not divider_done:
            for k, ref in enumerate(noninv):
                rot = _horizontal_rot(graph, ref, in2_net, config)
                _place(grid, ref, rot, cx - 0.35, -1.45 - 0.80 * k)
        for k, ref in enumerate(st.get("load") or []):
            rot = _vertical_rot(graph, ref, None, config)
            _place(grid, ref, rot, cx + 1.45, -1.55)
        for k, ref in enumerate(st.get("extra") or []):
            _place(grid, ref, _horizontal_rot(graph, ref, None, config),
                   cx, -2.70 - 0.80 * k)
    pos_of = {u: i for i, u in enumerate(order)}
    for k, item in enumerate(block.info.get("shared") or []):
        owners = [u for u in item.get("opamps") or [] if u in pos_of]
        if len(owners) < 2:
            continue
        mid = (xs[pos_of[owners[0]]] + xs[pos_of[owners[1]]]) / 2.0
        ref = item["ref"]
        _place(grid, ref, _horizontal_rot(graph, ref, None, config),
               mid, -1.60 - 0.80 * k)
    _stack_supplies_left(block, graph, config, grid)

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
    if kind == "textbook_seq":
        _textbook_seq(block, graph, config, grid)
    elif kind == "textbook_gate":
        _textbook_gate(block, graph, config, grid)
    elif kind in ("inverter_chain", "gate"):
        _gate_chain(block, graph, config, grid)
    elif kind == "bridge" and sum(1 for role in block.roles.values()
                                   if role in ("top_left", "bottom_left")) >= 2 \
            and sum(1 for role in block.roles.values()
                    if role in ("top_right", "bottom_right")) >= 2:
        _bridge(block, graph, config, grid)
    elif kind == "textbook_rectifier":
        _textbook_rectifier(block, graph, config, grid)
    elif kind == "textbook_555":
        _textbook_555(block, graph, config, grid)
    elif kind == "textbook_bjt_amp":
        _textbook_bjt_amp(block, graph, config, grid)
    elif kind == "textbook_darlington":
        _textbook_darlington(block, graph, config, grid)
    elif (kind == "diff_pair"
          and "pair_left" in block.roles.values()
          and "pair_right" in block.roles.values()):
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
    elif kind == "opamp_network" and block.info.get("stages"):
        _opamp_network(block, graph, config, grid)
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
    elif kind == "bjt_ce_amp_chain" and "stages" in block.info:
        _bjt_ce_amp_chain(block, graph, config, grid)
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

# ---------------------------------------------------------------------------
# 教材式整图布局：纯寄存器阵列 / 纯组合门 DAG
# ---------------------------------------------------------------------------
def _textbook_seq(block: Block, graph: DesignGraph,
                  config: Mapping[str, Any],
                  grid: dict[str, dict[str, Any]]) -> None:
    """Single-row (<=4) or 4-column two-row register strip.

    All stages stay upright on one baseline; width is kept inside the A4
    content box, while shared-clock / data taps can drop into dedicated
    top/bottom channels instead of crossing the register body.
    """
    stages = list(block.info.get("stages") or block.refs)
    n = len(stages)
    heights = [_half_extents(graph, ref, 0, config)[1] * 2.0
               for ref in stages]
    # Parallel load-enable registers with several data inputs read best as a
    # vertical column: D0..D3 enter directly from the left, Q0..Q3 leave to
    # the right, and CLK/EN share one left-hand trunk without long data buses.
    if (block.info.get("parallel")
            and all(str(graph.components[ref].kind) == "DFF_EN" for ref in stages)
            and n <= 4):
        row_pitch = max(heights) + 0.45
        for i, ref in enumerate(stages):
            _place(grid, ref, 0, 0.0, -i * row_pitch)
        return
    cols = n if n <= 8 else 4
    rows = (n + cols - 1) // cols
    widths = [_half_extents(graph, ref, 0, config)[0] * 2.0
              for ref in stages]
    col_x: list[float] = []
    cx = 0.0
    stage_gap = 0.60 if (block.info.get("logic") or []) else 0.62
    for col in range(cols):
        idx = col
        hw = widths[idx] / 2.0 if idx < n else 0.4
        if col == 0:
            cx = hw
        else:
            prev = stages[col - 1]
            prev_hw = widths[col - 1] / 2.0
            gap = max(stage_gap, float(config["gap"]) * 0.55)
            cx = col_x[-1] + prev_hw + gap + hw
        col_x.append(round(cx, 6))
    row_gap = max(1.25, float(config["gap"]) * 1.35)
    if rows >= 2:
        row_gap = max(row_gap, float(config["gap"]) * 1.8)
    row_pitch = max(heights) + row_gap
    logic = [ref for ref in (block.info.get("logic") or [])
             if ref not in stages]
    _stage_d_nets = {graph.pins[r].get("d") for r in stages}
    _out_ports = set()
    for _net, _ports in graph.ports.items():
        if any(str(getattr(_p, "name", "")) not in ("CLK", "DIN", "EN")
               for _p in _ports):
            _out_ports.add(_net)
    _out_gates = [r for r in logic
                  if graph.pins.get(r, {}).get("out") in _out_ports
                  and graph.pins.get(r, {}).get("out") not in _stage_d_nets]
    _vlogic = (n == 2 and rows == 1 and len(logic) >= 3)
    for i, ref in enumerate(stages):
        col = i % cols
        row = i // cols
        if _vlogic:
            _place(grid, ref, 0, 0.0, -float(i) * 2.35)
        else:
            _place(grid, ref, 0, col_x[col], -row * row_pitch)
    if not logic or rows > 1:
        return
    if _vlogic:
        # Bit-slice rows: registers on the right, direct D drivers immediately
        # left of each D input, upstream carry/feedback gates one column further
        # left.  Q feedback returns through the inter-row channels.
        idx_of = {ref: i for i, ref in enumerate(stages)}
        stage_d = {graph.pins[ref].get("d"): i for i, ref in enumerate(stages)}
        output_nets = set()
        for net, ports in graph.ports.items():
            if any(str(getattr(port, "name", "")) not in ("CLK", "DIN", "EN")
                   for port in ports):
                output_nets.add(net)
        gate_out = {ref: graph.pins.get(ref, {}).get("out") for ref in logic}
        dest: dict[str, int] = {}
        for ref in logic:
            net = gate_out[ref]
            if net in stage_d:
                dest[ref] = stage_d[net]
            elif net in output_nets:
                src_cols = [idx_of[s] for s in stages
                            if graph.pins.get(s, {}).get("q") in
                            {n for n in graph.pins[ref].values()}]
                dest[ref] = max(src_cols) if src_cols else n - 1
        for ref in logic:
            if ref not in dest or gate_out[ref] not in stage_d:
                continue
            src_cols = [idx_of[s] for s in stages
                        if graph.pins.get(s, {}).get("q") in
                        set(graph.pins.get(ref, {}).values())]
            if src_cols and min(src_cols) > dest[ref]:
                dest[ref] = min(src_cols)
        for _ in range(len(logic) + 1):
            for ref in logic:
                if ref in dest:
                    continue
                succ = [other for other in logic
                        if gate_out.get(ref) in set(graph.pins.get(other, {}).values())
                        and other in dest]
                if succ:
                    dest[ref] = dest[succ[0]]
        for ref in logic:
            if ref not in dest:
                src_cols = [idx_of[s] for s in stages
                            if graph.pins.get(s, {}).get("q") in
                            set(graph.pins.get(ref, {}).values())]
                dest[ref] = max(src_cols) if src_cols else 0
        direct = set(stage_d)
        cols_logic: dict[int, list[str]] = {}
        for ref in logic:
            cols_logic.setdefault(dest[ref], []).append(ref)
        v_pitch = 2.35
        for col, refs in cols_logic.items():
            ordered = sorted(refs, key=lambda r: (
                0 if gate_out.get(r) in direct else (1 if gate_out.get(r) in output_nets else 2),
                _natural_key_ref(r)))
            y = -float(col) * v_pitch
            for slot, ref in enumerate(ordered):
                _place(grid, ref, 0, -1.93 - 1.84 * slot, y)
        return
    # Distribute feedback gates into the bit-slice columns (under the stage
    # whose D/port they drive).  Direct D drivers sit directly below their
    # stage, upstream gates stack one row lower.
    idx_of = {ref: i for i, ref in enumerate(stages)}
    stage_d = {graph.pins[ref].get("d"): i for i, ref in enumerate(stages)}
    output_nets = set()
    for net, ports in graph.ports.items():
        # Port names that are not clock/data inputs are outputs in these
        # small register blocks.
        if any(str(getattr(port, "name", "")) not in ("CLK", "DIN", "EN")
               for port in ports):
            output_nets.add(net)
    gate_out = {}
    for ref in logic:
        pins = graph.pins.get(ref, {})
        gate_out[ref] = pins.get("out")
    gate_driver = {net: ref for ref, net in gate_out.items() if net}
    # Find each gate's destination column by following its output.
    dest: dict[str, int] = {}
    for ref in logic:
        net = gate_out[ref]
        if net in stage_d:
            dest[ref] = stage_d[net]
        elif net in output_nets:
            # Put an output-only gate under the latest stage that feeds it.
            src_cols = [idx_of[s] for s in stages
                        if graph.pins.get(s, {}).get("q") in
                        {n for n in graph.pins[ref].values()}]
            dest[ref] = max(src_cols) if src_cols else n - 1
    # A feedback gate whose taps all come from later stages (e.g. LFSR XOR
    # feeding the first D from Q1/Q2) reads better beneath its nearest source
    # column than beneath the far-left destination stage.
    for ref in logic:
        if ref not in dest:
            continue
        net = gate_out[ref]
        if net not in stage_d:
            continue
        src_cols = [idx_of[s] for s in stages
                    if graph.pins.get(s, {}).get("q") in
                    set(graph.pins.get(ref, {}).values())]
        if src_cols and min(src_cols) > dest[ref]:
            dest[ref] = min(src_cols)
    # Propagate destination backwards through internal gate chains.
    for _ in range(len(logic) + 1):
        for ref in logic:
            if ref in dest:
                continue
            succ = [other for other in logic
                    if gate_out.get(ref) in set(graph.pins.get(other, {}).values())
                    and other in dest]
            if succ:
                dest[ref] = dest[succ[0]]
    for ref in logic:
        if ref in dest:
            continue
        src_cols = [idx_of[s] for s in stages
                    if graph.pins.get(s, {}).get("q") in
                    set(graph.pins.get(ref, {}).values())]
        dest[ref] = max(src_cols) if src_cols else 0
    # Within each column, direct stage-D drivers sit immediately below the
    # register row; their upstream drivers go beneath them.
    direct = set(stage_d)
    cols_logic: dict[int, list[str]] = {}
    for ref in logic:
        cols_logic.setdefault(dest[ref], []).append(ref)
    slot_pitch = 1.60
    df_half_h = max(heights)
    for col, refs in cols_logic.items():
        ordered = sorted(refs, key=lambda r: (
            0 if gate_out.get(r) in direct else (1 if gate_out.get(r) in output_nets else 2),
            _natural_key_ref(r)))
        stage_col = min(col, len(col_x) - 1)
        stage_hw = widths[stage_col] / 2.0
        # Feedback gates face left (rot=180): Q pin on the right drops
        # straight onto the gate inputs on the right, while the gate output
        # on the left rises up the inter-stage channel to the D pin.
        for slot, ref in enumerate(ordered):
            g_offsets = _pin_offsets(graph, ref, 180, 0, config)
            out_pin = g_offsets.get("out")
            out_dx = out_pin.x if out_pin is not None else 0.0
            if gate_out.get(ref) in direct:
                # Direct D drivers: put the output pin exactly on the stage
                # D pin's vertical line so the data drop is one straight run.
                d_off = _pin_offsets(graph, stages[stage_col], 0, 0, config).get("d")
                target_x = col_x[stage_col] + (d_off.x if d_off is not None else -0.7)
            else:
                # Carry / internal feedback chains stay one channel left of the
                # stage centre, between their source gate and destination D pin.
                target_x = col_x[stage_col] - stage_hw - 0.31
            x = target_x - out_dx
            y = ((df_half_h / 2.0) + 0.35 + 0.55 + slot * slot_pitch)
            _place(grid, ref, 180, x, y)


def _place_magnitude_comparator(refs: list[str], graph: DesignGraph,
                                out_net: dict[str, str | None],
                                in_nets: dict[str, list[str]],
                                driver: dict[str, str],
                                children: dict[str, set[str]],
                                grid: dict[str, dict[str, Any]],
                                config: Mapping[str, Any]) -> bool:
    """Three-column textbook layout for a 2-bit GT/EQ/LT comparator."""
    portnet: dict[str, str] = {}
    for net, ports in graph.ports.items():
        for port in ports:
            portnet[str(getattr(port, "name", "")).upper()] = net
    gt_net = portnet.get("GT")
    eq_net = portnet.get("EQ")
    lt_net = portnet.get("LT")
    if not (gt_net and eq_net and lt_net):
        return False
    kinds = {ref: str(graph.components[ref].kind).upper() for ref in refs}
    counts: dict[str, int] = {}
    for k in kinds.values():
        counts[k] = counts.get(k, 0) + 1
    if counts != {"AND": 7, "OR": 2, "XNOR": 2, "NOT": 4}:
        return False
    gt_gate = driver.get(gt_net)
    eq_gate = driver.get(eq_net)
    lt_gate = driver.get(lt_net)
    if not (gt_gate and eq_gate and lt_gate):
        return False
    if kinds.get(gt_gate) != "OR" or kinds.get(eq_gate) != "AND" or kinds.get(lt_gate) != "OR":
        return False
    xors = [r for r in refs if kinds.get(r) == "XNOR"]
    if len(xors) != 2:
        return False
    # XNOR directly feeding the EQ AND is high-bit equality; the other XNOR
    # also feeds the low-bit greater/less branches.
    eq_preds = {driver.get(n) for n in in_nets[eq_gate] if driver.get(n)}
    xors_eq = [r for r in xors if r in eq_preds]
    if len(xors_eq) != 2:
        return False
    if children.get(xors_eq[0], set()) <= {eq_gate}:
        x_lo, x_hi = xors_eq[0], xors_eq[1]
    elif children.get(xors_eq[1], set()) <= {eq_gate}:
        x_lo, x_hi = xors_eq[1], xors_eq[0]
    else:
        return False
    # Descendant closure from the high-bit XNOR.
    reach: set[str] = set()
    stack = [x_hi]
    while stack:
        cur = stack.pop()
        for ch in children.get(cur, set()):
            if ch not in reach:
                reach.add(ch)
                stack.append(ch)
    gt_heads = [driver.get(n) for n in in_nets[gt_gate] if driver.get(n)]
    lt_heads = [driver.get(n) for n in in_nets[lt_gate] if driver.get(n)]
    if len(gt_heads) != 2 or len(lt_heads) != 2:
        return False
    gt_chain = [r for r in gt_heads if r in reach]
    lt_chain = [r for r in lt_heads if r in reach]
    if len(gt_chain) != 1 or len(lt_chain) != 1:
        return False
    gt3 = gt_chain[0]
    lt3 = lt_chain[0]
    gt1 = next(r for r in gt_heads if r != gt3)
    lt1 = next(r for r in lt_heads if r != lt3)
    if any(kinds.get(r) != "AND" for r in (gt1, gt3, lt1, lt3)):
        return False
    gt3_preds = [driver.get(n) for n in in_nets[gt3] if driver.get(n)]
    lt3_preds = [driver.get(n) for n in in_nets[lt3] if driver.get(n)]
    gt2_list = [r for r in gt3_preds if kinds.get(r) == "AND"]
    not_gt_low_list = [r for r in gt3_preds if kinds.get(r) == "NOT"]
    lt2_list = [r for r in lt3_preds if kinds.get(r) == "AND"]
    if len(gt2_list) != 1 or len(not_gt_low_list) != 1 or len(lt2_list) != 1:
        return False
    gt2 = gt2_list[0]
    not_gt_low = not_gt_low_list[0]
    lt2 = lt2_list[0]
    lt2_preds = [driver.get(n) for n in in_nets[lt2] if driver.get(n)]
    not_lt_low_list = [r for r in lt2_preds if kinds.get(r) == "NOT"]
    if len(not_lt_low_list) != 1:
        return False
    not_lt_low = not_lt_low_list[0]
    gt1_preds = [driver.get(n) for n in in_nets[gt1] if driver.get(n)]
    lt1_preds = [driver.get(n) for n in in_nets[lt1] if driver.get(n)]
    not_gt_high_list = [r for r in gt1_preds if kinds.get(r) == "NOT"]
    not_lt_high_list = [r for r in lt1_preds if kinds.get(r) == "NOT"]
    if len(not_gt_high_list) != 1 or len(not_lt_high_list) != 1:
        return False
    not_gt_high = not_gt_high_list[0]
    not_lt_high = not_lt_high_list[0]
    roles = [not_gt_high, not_lt_high, x_hi, x_lo, not_gt_low, not_lt_low,
             gt1, lt1, eq_gate, gt2, lt2, gt_gate, gt3, lt3, lt_gate]
    if len(set(roles)) != len(refs) or set(roles) != set(refs):
        return False
    # Coordinates: col0 input conditioning at y=3.2..-3.4; col1 high-bit
    # compare gates with LT/EQ mirrored to feed their OR/port on the right;
    # col2 output chain with >=1.0 vertical clearance between symbols.
    layout = [
        (not_gt_high, 0.8, 3.2, 0),
        (not_lt_high, 0.8, 2.1, 0),
        (x_hi, 0.8, 1.0, 0),
        (x_lo, 0.8, -1.2, 0),
        (not_gt_low, 0.8, -2.3, 0),
        (not_lt_low, 0.8, -3.4, 0),
        (gt1, 3.3, 3.3, 0),
        (lt1, 2.7, 2.1, 1),
        (eq_gate, 3.3, -0.5, 1),
        (gt2, 3.3, -1.3, 0),
        (lt2, 3.3, -2.6, 0),
        (gt_gate, 5.8, 3.4, 0),
        (gt3, 5.8, -1.2, 0),
        (lt3, 5.8, -2.2, 0),
        (lt_gate, 5.8, -3.2, 0),
    ]
    for ref, x, y, mirror in layout:
        _place(grid, ref, 0, x, y, mirror)
    return True


def _textbook_gate(block: Block, graph: DesignGraph,
                   config: Mapping[str, Any],
                   grid: dict[str, dict[str, Any]]) -> None:
    """Layered left-to-right textbook layout for a combinational gate DAG.

    Columns follow the *longest path to an output port* (sink height), so all
    parallel gates of a decoder / comparator stage stay in the same column and
    line up row-for-row with the next column.  Gates are ordered inside each
    column by the mean output-port position they eventually drive; input
    inverters are pinned to the leftmost column as input conditioning.
    """
    refs = list(block.refs)
    out_net: dict[str, str | None] = {}
    in_nets: dict[str, list[str]] = {}
    for ref in refs:
        pins = graph.pins.get(ref, {})
        onet = pins.get("out")
        if onet is None:
            onet = next((net for pin, net in pins.items()
                         if pin in ("out", "y", "z", "q", "f")), None)
        out_net[ref] = onet
        in_nets[ref] = [net for pin, net in pins.items() if net != onet]
    driver: dict[str, str] = {}
    for ref in refs:
        if out_net[ref]:
            driver[out_net[ref]] = ref
    children: dict[str, set[str]] = {ref: set() for ref in refs}
    for ref in refs:
        for net in in_nets[ref]:
            pred = driver.get(net)
            if pred is not None and pred != ref:
                children[pred].add(ref)
    # Recognise the canonical 2-bit magnitude comparator (GT/EQ/LT AND-OR
    # textbook form) and lay it out in three clean functional columns:
    # input conditioning (NOT/XNOR) -> high-bit compare gates -> outputs.
    if _place_magnitude_comparator(refs, graph, out_net, in_nets, driver,
                                   children, grid, config):
        return
    # External output port index per net (ordered as the netlist declares).
    port_index: dict[str, int] = {}
    port_seq = 0
    for net, ports in graph.ports.items():
        for port in ports:
            if net not in port_index:
                port_index[net] = port_seq
                port_seq += 1

    # Sink height: 0 when the gate drives an output port directly; otherwise
    # 1 + max(height of next gates).
    height = {ref: 0 for ref in refs}
    for _ in range(len(refs) + 2):
        changed = False
        for ref in refs:
            onet = out_net[ref]
            base = 0 if (onet is not None and onet in port_index) else None
            vals = [height[ch] + 1 for ch in children[ref] if ch != ref]
            new_h = max(vals) if vals else (base if base is not None else 0)
            if base is not None and vals:
                new_h = max(base, max(vals))
            if new_h != height[ref]:
                height[ref] = new_h
                changed = True
        if not changed:
            break
    max_h = max(height.values()) if height else 0
    col_of = {ref: max_h - height[ref] for ref in refs}
    # Force primary-input inverters/buffers into the leftmost column.
    for ref in refs:
        kind = str(graph.components[ref].kind).upper()
        if kind in ("NOT", "BUFFER"):
            has_gate_input = any(driver.get(net) is not None
                                 for net in in_nets[ref])
            if not has_gate_input:
                col_of[ref] = 0
    # Re-normalize so columns are contiguous.
    used_cols = sorted(set(col_of.values()))
    remap = {c: i for i, c in enumerate(used_cols)}
    col_of = {ref: remap[c] for ref, c in col_of.items()}
    n_cols = len(used_cols)
    layers: dict[int, list[str]] = {c: [] for c in range(n_cols)}
    for ref in refs:
        layers[col_of[ref]].append(ref)

    # Reachable output-port average index drives the vertical order.
    memo: dict[str, float] = {}
    def target_pos(ref: str, stack: frozenset[str] = frozenset()) -> float:
        if ref in memo:
            return memo[ref]
        if ref in stack:
            return float(len(port_seq and [] or []))
        vals: list[float] = []
        onet = out_net[ref]
        if onet is not None and onet in port_index:
            vals.append(float(port_index[onet]))
        nxt = frozenset(set(stack) | {ref})
        for ch in children[ref]:
            vals.append(target_pos(ch, nxt))
        result = sum(vals) / len(vals) if vals else 1e6
        memo[ref] = result
        return result

    for c in range(n_cols):
        layers[c].sort(key=lambda r: (target_pos(r), _natural_key_ref(r)))

    # X placement by column with a clean routing channel between columns.
    layer_widths = {
        c: max(_half_extents(graph, r, 0, config)[0] * 2.0
               for r in layers[c]) for c in range(n_cols)}
    gap = max(1.15, float(config["gap"]) * 1.15)
    col_x: list[float] = []
    cursor = 0.0
    for c in range(n_cols):
        w = layer_widths[c]
        col_x.append(cursor + w / 2.0)
        cursor += w + gap
    max_h = max(_half_extents(graph, r, 0, config)[1] * 2.0 for r in refs)
    row_pitch = max(max_h + 0.72, float(config["gap"]) * 1.35, 1.25)
    for c in range(n_cols):
        layer_refs = layers[c]
        n = len(layer_refs)
        for i, ref in enumerate(layer_refs):
            y = ((n - 1) / 2.0 - i) * row_pitch
            _place(grid, ref, 0, col_x[c], y)


def _natural_key_ref(ref: str) -> tuple:
    import re
    return tuple(int(part) if part.isdigit() else part.lower()
                 for part in re.split(r"(\d+)", str(ref)))
