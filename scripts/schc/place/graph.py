#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布局引擎的器件形状与设计图。

职责：
  1. 把 SymbolSpec（symbols 注册表）读成布局用的 `PartShape`（本地坐标）。
  2. 提供唯一的 **pose 变换**：world = translate ∘ rotate(rot) ∘ mirror(mirror)。
     契约 §1：mirror=1 表示 x 轴镜像（y 取反）；rot 为逆时针 90° 的整数倍。
  3. 把 Sheet 读成 `DesignGraph`：器件、网络、引脚归属、端口、器件角色。

本模块只依赖 schc.geometry 与 schc.ir；SymbolSpec 只用鸭子类型读取，不在
运行时 import（保持依赖方向 place → ir/geometry）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from ..geometry import Point, Rect
from ..ir import Component, Net, Port, Sheet

# 器件角色（由引脚名集合/符号 class 判定，与具体几何无关）
ROLE_TWO_TERMINAL = "two_terminal"
ROLE_TRANSISTOR = "transistor"
ROLE_OPAMP = "opamp"
ROLE_GATE = "gate"
ROLE_BLOCK = "block"
ROLE_TERMINAL = "terminal"

# 模拟器件引脚语义：左侧控制端，上/下为沟道端（与 v1 符号库口径一致）。
_SEMANTIC_SIDES: dict[frozenset[str], dict[str, str]] = {
    frozenset({"B", "C", "E"}): {"B": "left", "C": "up", "E": "down"},
    frozenset({"G", "D", "S"}): {"G": "left", "D": "up", "S": "down"},
}

_LEFT_HINTS = ("in", "clk", "en", "d", "s", "r", "j", "k", "t", "a", "addr",
               "we", "ctrl", "coil")
_RIGHT_HINTS = ("out", "y", "q", "qn", "dout", "com", "no", "nc", "if")


@dataclass(frozen=True)
class PartShape:
    """器件的本地形状：引脚连接点 + 墨迹/引脚外接矩形（格）。"""

    ref: str
    kind: str
    klass: str
    pins: dict[str, Point]
    bbox: Rect
    derived: bool = False  # True = 注册表缺该 kind，按通用规则推导

    @property
    def pin_names(self) -> tuple[str, ...]:
        return tuple(sorted(self.pins))


@dataclass(frozen=True)
class WorldPart:
    """落在 sheet 坐标里的器件（只读测量结果）。"""

    ref: str
    kind: str
    pose: dict[str, Any]
    bbox: Rect
    pins: dict[str, Point]


def transform_offset(point: Point, rot: int, mirror: int = 0,
                     mirror_axis: str = "x") -> Point:
    """本地偏移 → 世界偏移。mirror 先做，再逆时针旋转 rot 度。"""
    x, y = point.x, point.y
    if mirror:
        if mirror_axis == "y":
            x = -x
        else:
            y = -y
    steps = (int(rot) // 90) % 4
    if steps == 0:
        return Point(x, y)
    if steps == 1:
        return Point(-y, x)
    if steps == 2:
        return Point(-x, -y)
    return Point(y, -x)


def world_shape(shape: PartShape, x: float, y: float, rot: int,
                mirror: int = 0, mirror_axis: str = "x") -> WorldPart:
    """按 pose 把本地形状变换到 sheet 坐标（纯函数，不改输入）。"""
    steps = (int(rot) // 90) % 4
    if mirror:
        if mirror_axis == "y":
            flip_x, flip_y = True, False
        else:
            flip_x, flip_y = False, True
    else:
        flip_x = flip_y = False
    pins: dict[str, Point] = {}
    for name, pin in shape.pins.items():
        px, py = pin.x, pin.y
        if flip_x:
            px = -px
        if flip_y:
            py = -py
        if steps == 0:
            ox, oy = px, py
        elif steps == 1:
            ox, oy = -py, px
        elif steps == 2:
            ox, oy = -px, -py
        else:
            ox, oy = py, -px
        pins[name] = Point(x + ox, y + oy)
    bb = shape.bbox
    bx0, bx1, by0, by1 = bb.x0, bb.x1, bb.y0, bb.y1
    if flip_x:
        bx0, bx1 = -bx1, -bx0
    if flip_y:
        by0, by1 = -by1, -by0
    if steps == 0:
        tx0, tx1, ty0, ty1 = bx0, bx1, by0, by1
    elif steps == 1:
        tx0, tx1, ty0, ty1 = -by1, -by0, bx0, bx1
    elif steps == 2:
        tx0, tx1, ty0, ty1 = -bx1, -bx0, -by1, -by0
    else:
        tx0, tx1, ty0, ty1 = by0, by1, -bx1, -bx0
    return WorldPart(ref=shape.ref, kind=shape.kind,
                     pose={"x": x, "y": y, "rot": int(rot), "mirror": int(mirror)},
                     bbox=Rect(x + tx0, y + ty0, x + tx1, y + ty1), pins=pins)


def shape_from_spec(ref: str, spec: Any, fallback_size: Sequence[float]) -> PartShape:
    """SymbolSpec → PartShape（鸭子类型；不依赖 symbols 模块的运行时导入）。

    兼容两种输入：SymbolSpec 对象，或同构的 plain dict（前端直接传 JSON 时）。
    """
    if isinstance(spec, Mapping):
        raw_pins = list(spec.get("pins") or [])
        raw_bbox = spec.get("bbox")
        klass = str(spec.get("class") or spec.get("klass") or "")
        kind = str(spec.get("kind") or ref)
    else:
        raw_pins = list(getattr(spec, "pins", None) or [])
        raw_bbox = getattr(spec, "bbox", None)
        klass = str(getattr(spec, "klass", "") or "")
        kind = str(getattr(spec, "kind", ref) or ref)
    pins: dict[str, Point] = {}
    for pin in raw_pins:
        name = str(pin.get("name"))
        at = pin.get("at") or (0.0, 0.0)
        pins[name] = Point(float(at[0]), float(at[1]))
    bbox_raw = list(raw_bbox or _bbox_from_size(fallback_size))
    bbox = Rect(float(bbox_raw[0]), float(bbox_raw[1]),
                float(bbox_raw[2]), float(bbox_raw[3]))
    return PartShape(ref=ref, kind=kind, klass=klass, pins=pins,
                     bbox=bbox, derived=False)


def _bbox_from_size(size: Sequence[float]) -> list[float]:
    width, height = float(size[0]), float(size[1])
    return [-width / 2.0, -height / 2.0, width / 2.0, height / 2.0]


def _pin_side(name: str, index: int, total: int) -> str:
    """无几何库时的引脚方位推断：只按引脚语义命名，不含任何坐标字面量。"""
    lowered = name.lower()
    if lowered in ("b", "g") or lowered.startswith("in") or lowered in _LEFT_HINTS:
        return "left"
    if lowered in ("out", "y", "q", "qn") or lowered.startswith("out"):
        return "right"
    if lowered in ("c", "d") or lowered in ("vcc", "vdd"):
        return "up"
    if lowered in ("e", "s") or lowered in ("gnd", "vss"):
        return "down"
    # 兜底：左侧一半、右侧一半，自上而下分布
    return "left" if index < (total + 1) // 2 else "right"


def derive_shape(ref: str, kind: str, pin_names: Iterable[str],
                 fallback_size: Sequence[float]) -> PartShape:
    """注册表缺该 kind 时的通用形状推导（无具体符号几何字面量）。

    语义引脚（B/C/E、G/D/S、in/out…）按电路惯例落到左/上/下/右；
    其余按数量均分左右两列。坐标只由 fallback_size（配置项，默认单位方格）
    缩放得到。
    """
    names = [str(n) for n in pin_names]
    if not names:
        raise ValueError("component %s has no resolvable pins" % ref)
    x0, y0, x1, y1 = _bbox_from_size(fallback_size)
    hx, hy = (x1 - x0) / 2.0, (y1 - y0) / 2.0
    semantic = _SEMANTIC_SIDES.get(frozenset(names))
    sides: dict[str, str] = {}
    if semantic is not None:
        sides = {name: semantic[name] for name in names}
    else:
        for index, name in enumerate(names):
            sides[name] = _pin_side(name, index, len(names))
    buckets: dict[str, list[str]] = {"left": [], "right": [], "up": [], "down": []}
    for name in names:
        buckets[sides[name]].append(name)
    pins: dict[str, Point] = {}
    for side, members in buckets.items():
        count = len(members)
        for index, name in enumerate(members):
            frac = (index + 1.0) / (count + 1.0)   # 自上而下等分
            spread = hy * (1.0 - 2.0 * frac)
            if side == "left":
                pins[name] = Point(-hx, spread)
            elif side == "right":
                pins[name] = Point(hx, spread)
            elif side == "up":
                pins[name] = Point(hx * (1.0 - 2.0 * frac), hy)
            else:
                pins[name] = Point(hx * (1.0 - 2.0 * frac), -hy)
    return PartShape(ref=ref, kind=kind, klass="", pins=pins,
                     bbox=Rect(x0, y0, x1, y1), derived=True)


def device_role(shape: PartShape, config: Mapping[str, Any]) -> str:
    """由引脚集合/kind 判定器件角色（布局模板分发用）。"""
    kind = shape.kind
    if kind in tuple(config.get("ground_kinds", ())):
        return ROLE_TERMINAL
    if kind in tuple(config.get("port_kinds", ())):
        return ROLE_TERMINAL
    if kind in tuple(config.get("source_kinds", ())):
        return ROLE_TWO_TERMINAL
    names = set(shape.pins)
    if {"B", "C", "E"} <= names or {"G", "D", "S"} <= names:
        return ROLE_TRANSISTOR
    # Gate symbols deliberately reuse the in1/in2/out pin names of an op-amp;
    # without the kind check every AND/XOR became an ``opamp_stage`` block and
    # the digital layout degenerated into five independent op-amp stages.
    if kind in tuple(config.get("gate_kinds", ())):
        return ROLE_GATE
    if {"in1", "in2", "out"} <= names:
        return ROLE_OPAMP
    # Unknown devices with in/out pins (regulator ICs, modules) keep the legacy
    # gate role so block grouping/templates stay byte-identical to the frozen
    # natives; flow only applies gate-stage ranking to real logic gate kinds.
    if "out" in names and any(n.startswith("in") for n in names):
        return ROLE_GATE
    if len(names) == 1:
        return ROLE_TERMINAL
    if len(names) == 2:
        return ROLE_TWO_TERMINAL
    return ROLE_BLOCK


@dataclass
class DesignGraph:
    """一个 sheet 的布局视图（只读；构造时快照输入，不回写 DesignIR）。"""

    sheet_id: str
    components: dict[str, Component]
    shapes: dict[str, PartShape]
    nets: dict[str, Net]
    pins: dict[str, dict[str, str]]          # ref -> pin -> net name
    net_pins: dict[str, list[tuple[str, str]]]   # net -> [(ref, pin)]
    ports: dict[str, list[Port]]             # net -> ports
    net_kind: dict[str, str | None]          # net -> power/ground/None
    roles: dict[str, str]
    warnings: list[str] = field(default_factory=list)

    # ---- 便捷查询 -------------------------------------------------------
    def net_of(self, ref: str, pin: str) -> str | None:
        return self.pins.get(ref, {}).get(pin)

    def pins_of(self, ref: str) -> list[str]:
        return sorted(self.pins.get(ref, {}))

    def is_power(self, net: str) -> bool:
        return self.net_kind.get(net) == "power"

    def is_ground(self, net: str) -> bool:
        return self.net_kind.get(net) == "ground"

    def is_rail(self, net: str) -> bool:
        return self.net_kind.get(net) in ("power", "ground")

    def two_terminal_refs(self) -> list[str]:
        return [ref for ref, role in self.roles.items() if role == ROLE_TWO_TERMINAL]

    def shape(self, ref: str) -> PartShape:
        return self.shapes[ref]


def _net_kind(net: Net, config: Mapping[str, Any]) -> str | None:
    if net.klass in ("power", "ground"):
        return net.klass
    name = str(net.name).upper()
    if name in tuple(str(x).upper() for x in config.get("power_names", ())):
        return "power"
    if name in tuple(str(x).upper() for x in config.get("ground_names", ())):
        return "ground"
    return None


def _collect_pin_names(sheet: Sheet, ref: str) -> list[str]:
    names: list[str] = []
    for net in sheet.nets:
        for pin in net.pins:
            if pin.component == ref and pin.pin not in names:
                names.append(pin.pin)
    return names


def build_graph(sheet: Sheet, symbols: Mapping[str, Any] | None,
                config: Mapping[str, Any]) -> DesignGraph:
    """Sheet → DesignGraph。symbols 缺 kind 时按配置兜底推导。"""
    registry = dict(symbols or {})
    components: dict[str, Component] = {}
    shapes: dict[str, PartShape] = {}
    warnings: list[str] = []
    for comp in sheet.components:
        if comp.ref in components:
            raise ValueError("sheet %s: duplicate component ref %s"
                             % (sheet.id, comp.ref))
        components[comp.ref] = comp
        spec = registry.get(comp.kind)
        if spec is not None and getattr(spec, "dynamic_pins", None):
            from ..symbols.dynamic import expand_dynamic
            spec = expand_dynamic(spec, dict(comp.params or {}))
        if spec is not None:
            shapes[comp.ref] = shape_from_spec(comp.ref, spec,
                                               config["fallback_size"])
        else:
            if not config.get("derive_missing", True):
                raise ValueError("sheet %s: symbol kind %r missing from registry"
                                 % (sheet.id, comp.kind))
            pin_names = _collect_pin_names(sheet, comp.ref)
            shapes[comp.ref] = derive_shape(comp.ref, comp.kind, pin_names,
                                            config["fallback_size"])
            warnings.append("derived shape for %s (%s): kind not in registry"
                            % (comp.ref, comp.kind))
    nets: dict[str, Net] = {}
    net_pins: dict[str, list[tuple[str, str]]] = {}
    pins: dict[str, dict[str, str]] = {ref: {} for ref in components}
    for net in sheet.nets:
        if net.name in nets:
            raise ValueError("sheet %s: duplicate net %s" % (sheet.id, net.name))
        nets[net.name] = net
        net_pins[net.name] = []
        for pin in net.pins:
            if pin.component not in components:
                warnings.append("net %s references missing component %s"
                                % (net.name, pin.component))
                continue
            net_pins[net.name].append((pin.component, pin.pin))
            pins[pin.component][pin.pin] = net.name
    ports: dict[str, list[Port]] = {}
    for port in sheet.ports:
        ports.setdefault(port.net, []).append(port)
        if port.net not in nets:
            warnings.append("port %s references missing net %s"
                            % (port.name, port.net))
    net_kind = {name: _net_kind(net, config) for name, net in nets.items()}
    roles = {ref: device_role(shapes[ref], config) for ref in components}
    return DesignGraph(sheet_id=sheet.id, components=components, shapes=shapes,
                       nets=nets, pins=pins, net_pins=net_pins, ports=ports,
                       net_kind=net_kind, roles=roles, warnings=warnings)


def pins_world(shape: PartShape, pose: Mapping[str, Any],
               mirror_axis: str = "x") -> dict[str, Point]:
    world = world_shape(shape, float(pose["x"]), float(pose["y"]),
                        int(pose["rot"]), int(pose["mirror"]), mirror_axis)
    return world.pins


__all__ = [
    "PartShape", "WorldPart", "DesignGraph", "ROLE_TWO_TERMINAL",
    "ROLE_TRANSISTOR", "ROLE_OPAMP", "ROLE_GATE", "ROLE_BLOCK", "ROLE_TERMINAL",
    "transform_offset", "world_shape", "shape_from_spec", "derive_shape",
    "device_role", "build_graph", "pins_world",
]