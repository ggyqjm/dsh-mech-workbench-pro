#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布线的几何模型。

把 :class:`schc.ir.Design`、Placement/PageIR dict 与 SymbolSpec registry 归一化成
布线器内部使用的 ``SheetModel``：绝对坐标下的引脚、器件本体矩形、网表、图页
约束与图纸边界。本模块只依赖 ``schc.ir`` / ``schc.geometry`` / ``schc.symbols.spec``。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .. import ir
from ..geometry import Point, Rect
from ..symbols.canonical import GATE_KINDS
from ..symbols.spec import SymbolSpec

_EPS = 1e-9


# ---------------------------------------------------------------------------
# 输入归一化
# ---------------------------------------------------------------------------
def design_from_dict(data: Mapping[str, Any]) -> ir.Design:
    """Build a Design dataclass from the JSON form of DesignIR."""
    sheets: list[ir.Sheet] = []
    for sheet_data in data.get("sheets", []):
        components = []
        for c in sheet_data.get("components", []):
            pose_data = c.get("pose") or {}
            components.append(ir.Component(
                ref=str(c["ref"]),
                kind=str(c["kind"]),
                pose=ir.Pose(
                    x=float(pose_data.get("x", 0.0)),
                    y=float(pose_data.get("y", 0.0)),
                    rot=int(pose_data.get("rot", 0)),
                    mirror=int(pose_data.get("mirror", 0)),
                ),
                params=dict(c.get("params") or {}),
            ))
        nets = []
        for n in sheet_data.get("nets", []):
            nets.append(ir.Net(
                name=str(n["name"]),
                pins=[ir.PinRef.parse(str(p)) for p in n.get("pins", [])],
                klass=str(n.get("class") or n.get("klass") or "analog"),
                constraints=dict(n.get("constraints") or {}),
            ))
        ports = [ir.Port(name=str(p["name"]), net=str(p["net"]),
                         direction=str(p.get("direction", "passive")))
                 for p in sheet_data.get("ports", [])]
        sheets.append(ir.Sheet(
            id=str(sheet_data.get("id", "main")),
            components=components,
            nets=nets,
            ports=ports,
            constraints=list(sheet_data.get("constraints") or []),
        ))
    if not sheets:
        sheets = [ir.Sheet()]
    return ir.Design(sheets=sheets, styles=dict(data.get("styles") or {}),
                     version=int(data.get("version", 2)))


def normalize_design(design: ir.Design | Mapping[str, Any]) -> ir.Design:
    """Accept a Design dataclass or its JSON dict form."""
    if isinstance(design, ir.Design):
        return design
    if isinstance(design, Mapping):
        return design_from_dict(design)
    raise TypeError("design must be schc.ir.Design or mapping, got %r" % type(design))


def _pose_from_value(value: Any) -> ir.Pose:
    if isinstance(value, ir.Pose):
        return value
    if isinstance(value, Mapping):
        return ir.Pose(x=float(value.get("x", 0.0)), y=float(value.get("y", 0.0)),
                       rot=int(value.get("rot", 0)), mirror=int(value.get("mirror", 0)))
    raise TypeError("pose must be ir.Pose or mapping, got %r" % type(value))


def _placement_dict(placement: Any) -> dict[str, Any]:
    if placement is None:
        return {}
    if isinstance(placement, Mapping):
        return dict(placement)
    if hasattr(placement, "as_dict"):
        return dict(placement.as_dict())
    raise TypeError("placement must be a mapping, got %r" % type(placement))


def _symbol_spec(value: Any, kind: str) -> SymbolSpec:
    if isinstance(value, SymbolSpec):
        return value
    if isinstance(value, Mapping):
        data = dict(value)
        data.setdefault("kind", kind)
        return SymbolSpec.from_dict(data)
    # Duck-typed object with pins/body attributes: rebuild through dict form.
    if hasattr(value, "pins") and hasattr(value, "body"):
        data = {
            "kind": getattr(value, "kind", kind),
            "class": getattr(value, "klass", "passive"),
            "pins": list(getattr(value, "pins")),
            "body": list(getattr(value, "body")),
            "bbox": list(getattr(value, "bbox", [-0.5, -0.5, 0.5, 0.5])),
        }
        return SymbolSpec.from_dict(data)
    raise TypeError("symbol registry value for %r must be SymbolSpec or mapping" % kind)


class SymbolRegistry:
    """Uniform lookup over dict / list symbol registries."""

    def __init__(self, symbols: Any) -> None:
        self._specs: dict[str, SymbolSpec] = {}
        if symbols is None:
            return
        if isinstance(symbols, Mapping):
            items: Iterable[tuple[str, Any]] = [(str(k), v) for k, v in symbols.items()]
        elif isinstance(symbols, (list, tuple)):
            items = [((getattr(v, "kind", None) or str(i)), v)
                     for i, v in enumerate(symbols)]
        else:
            # Object exposing .symbols mapping
            inner = getattr(symbols, "symbols", None)
            if isinstance(inner, Mapping):
                items = [(str(k), v) for k, v in inner.items()]
            else:
                raise TypeError("symbols must be a mapping/list of SymbolSpec, got %r"
                                % type(symbols))
        for kind, value in items:
            self._specs[str(kind)] = _symbol_spec(value, str(kind))

    def get(self, kind: str) -> SymbolSpec:
        try:
            return self._specs[kind]
        except KeyError:
            raise KeyError("symbol kind %r not found in registry" % (kind,)) from None

    def __contains__(self, kind: object) -> bool:
        return str(kind) in self._specs

    def kinds(self) -> list[str]:
        return sorted(self._specs)


# ---------------------------------------------------------------------------
# 数据模型
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PinGeom:
    """Absolute pin geometry for one component pin."""

    ref: str
    name: str
    point: Point
    direction: Point  # unit vector pointing outwards
    net: str = ""

    @property
    def key(self) -> str:
        return "%s.%s" % (self.ref, self.name)


@dataclass
class ComponentGeom:
    ref: str
    kind: str
    pose: ir.Pose
    body_rect: Rect
    bbox_rect: Rect
    pins: list[PinGeom] = field(default_factory=list)


@dataclass
class NetSpec:
    name: str
    klass: str
    pins: list[PinGeom] = field(default_factory=list)
    constraints: dict[str, Any] = field(default_factory=dict)

    @property
    def terminals(self) -> list[PinGeom]:
        return list(self.pins)


@dataclass
class SheetModel:
    sheet_id: str
    components: dict[str, ComponentGeom]
    pins: dict[str, PinGeom]
    nets: list[NetSpec]
    bodies: list[Rect]
    bounds: Rect
    constraints: list[dict[str, Any]] = field(default_factory=list)
    ports: list[dict[str, Any]] = field(default_factory=list)
    page_margin: float = 0.30
    page_width: float = 0.0
    page_height: float = 0.0
    digital: bool = False

    def net(self, name: str) -> NetSpec | None:
        for net in self.nets:
            if net.name == name:
                return net
        return None


# ---------------------------------------------------------------------------
# 变换
# ---------------------------------------------------------------------------
def transform_point(point: Point, pose: ir.Pose) -> Point:
    """Apply mirror (x-axis) then CCW rotation then translation."""
    x, y = point.x, point.y
    if pose.mirror:
        y = -y
    rot = pose.rot % 360
    if rot == 90:
        x, y = -y, x
    elif rot == 180:
        x, y = -x, -y
    elif rot == 270:
        x, y = y, -x
    elif rot != 0:
        raise ValueError("unsupported rotation %r" % (pose.rot,))
    return Point(pose.x + x, pose.y + y)


def transform_vector(vector: Point, pose: ir.Pose) -> Point:
    x, y = vector.x, vector.y
    if pose.mirror:
        y = -y
    rot = pose.rot % 360
    if rot == 90:
        x, y = -y, x
    elif rot == 180:
        x, y = -x, -y
    elif rot == 270:
        x, y = y, -x
    return Point(x, y)


_DIR_VECTORS = {
    "left": Point(-1.0, 0.0),
    "right": Point(1.0, 0.0),
    "up": Point(0.0, 1.0),
    "down": Point(0.0, -1.0),
}


def _body_points(spec: SymbolSpec) -> list[Point]:
    """All body-ink vertices, interpreting every primitive op correctly.

    ``SymbolSpec.body_points`` only uses two corners of a ``rect`` op; the v2
    contract defines ``rect`` as ``[x0, y0, x1, y1]``, so the router derives
    the full ink extent itself rather than depending on that helper.
    """
    points: list[Point] = []
    for primitive in spec.body:
        op = primitive.get("op")
        if op in ("line", "polyline", "polygon"):
            points.extend(Point(float(x), float(y)) for x, y in primitive.get("pts", []))
        elif op == "rect":
            raw = primitive.get("rect", [0.0, 0.0, 0.0, 0.0])
            if len(raw) >= 4:
                x0, y0, x1, y1 = (float(raw[0]), float(raw[1]),
                                  float(raw[2]), float(raw[3]))
                points.extend([Point(x0, y0), Point(x1, y0),
                               Point(x1, y1), Point(x0, y1)])
        elif op in ("circle", "arc"):
            center = primitive.get("c", [0.0, 0.0])
            radius = float(primitive.get("r", 0.0))
            cx, cy = float(center[0]), float(center[1])
            points.extend([Point(cx - radius, cy - radius),
                           Point(cx + radius, cy + radius)])
        elif op == "text":
            at = primitive.get("at", [0.0, 0.0])
            points.append(Point(float(at[0]), float(at[1])))
    return points


def _body_rect(spec: SymbolSpec) -> Rect:
    """Rect of the *body ink* in symbol coordinates (pins excluded)."""
    points = _body_points(spec)
    if not points:
        # No body ink: treat the whole bbox as the body so wires never cut through.
        return spec.bbox_rect
    return Rect(min(p.x for p in points), min(p.y for p in points),
                max(p.x for p in points), max(p.y for p in points))


def _unit_direction(value: Point) -> Point:
    if abs(value.x) >= abs(value.y):
        return Point(1.0 if value.x >= 0 else -1.0, 0.0)
    return Point(0.0, 1.0 if value.y >= 0 else -1.0)


def _pin_direction(pin_data: Mapping[str, Any], pin_point: Point,
                   body_center: Point) -> Point:
    raw = pin_data.get("dir")
    if raw in _DIR_VECTORS:
        return _DIR_VECTORS[str(raw)]
    delta = Point(pin_point.x - body_center.x, pin_point.y - body_center.y)
    if abs(delta.x) < _EPS and abs(delta.y) < _EPS:
        return Point(1.0, 0.0)
    return _unit_direction(delta)


def _transform_rect(rect: Rect, pose: ir.Pose) -> Rect:
    corners = [transform_point(Point(rect.x0, rect.y0), pose),
               transform_point(Point(rect.x1, rect.y0), pose),
               transform_point(Point(rect.x1, rect.y1), pose),
               transform_point(Point(rect.x0, rect.y1), pose)]
    return Rect(min(p.x for p in corners), min(p.y for p in corners),
                max(p.x for p in corners), max(p.y for p in corners))


def build_sheet_model(sheet: ir.Sheet, placement: Any, symbols: Any,
                      margin: float = 1.0) -> SheetModel:
    """Resolve all absolute geometry for one sheet."""
    placement_data = _placement_dict(placement)
    poses_raw = placement_data.get("poses") or {}
    sheet_sizes = placement_data.get("sheet_sizes") or {}
    registry = symbols if isinstance(symbols, SymbolRegistry) else SymbolRegistry(symbols)

    components: dict[str, ComponentGeom] = {}
    pins: dict[str, PinGeom] = {}
    bodies: list[Rect] = []
    content_rects: list[Rect] = []

    for comp in sheet.components:
        spec = registry.get(comp.kind)
        if getattr(spec, "dynamic_pins", None):
            # Parameterised symbols (IC/Block/HEADER/R_array/MIXER_RING) must
            # expand their pins from Component.params before routing; otherwise
            # every dynamic pin collapses to the body centre and the router
            # cannot distinguish the nets.
            try:
                from ..symbols.dynamic import expand_dynamic
                spec = expand_dynamic(spec, dict(comp.params or {}))
            except Exception:
                spec = registry.get(comp.kind)
        pose_value = poses_raw.get(comp.ref, comp.pose)
        pose = _pose_from_value(pose_value)
        local_body = _body_rect(spec)
        body_rect = _transform_rect(local_body, pose)
        local_bbox = spec.bbox_rect
        bbox_rect = _transform_rect(local_bbox, pose)
        body_center = body_rect.center

        comp_pins: list[PinGeom] = []
        for pin_data in spec.pins:
            name = str(pin_data.get("name"))
            local_point = spec.pin_point(name)
            world_point = transform_point(local_point, pose)
            local_dir = _pin_direction(pin_data, local_point, local_body.center)
            world_dir = _unit_direction(transform_vector(local_dir, pose))
            pin = PinGeom(ref=comp.ref, name=name, point=world_point,
                          direction=world_dir)
            comp_pins.append(pin)
            pins[pin.key] = pin
        components[comp.ref] = ComponentGeom(
            ref=comp.ref, kind=comp.kind, pose=pose, body_rect=body_rect,
            bbox_rect=bbox_rect, pins=comp_pins)
        bodies.append(body_rect)
        content_rects.append(body_rect)
        content_rects.extend(Rect(p.x, p.y, p.x, p.y) for p in
                             (pin.point for pin in comp_pins))

    nets: list[NetSpec] = []
    for net in sheet.nets:
        net_pins: list[PinGeom] = []
        for pin_ref in net.pins:
            key = str(pin_ref)
            if key not in pins:
                # The component may exist but the symbol lacks this pin: create a
                # synthetic point at the component body centre so the net still
                # participates in validation instead of crashing the route pass.
                if pin_ref.component in components:
                    comp_geom = components[pin_ref.component]
                    synthetic = PinGeom(ref=pin_ref.component, name=pin_ref.pin,
                                        point=comp_geom.body_rect.center,
                                        direction=Point(1.0, 0.0), net=net.name)
                    net_pins.append(synthetic)
                    pins[synthetic.key] = synthetic
                else:
                    raise KeyError("net %r references missing component %r"
                                   % (net.name, pin_ref.component))
                continue
            pin = pins[key]
            net_pins.append(PinGeom(ref=pin.ref, name=pin.name, point=pin.point,
                                    direction=pin.direction, net=net.name))
        nets.append(NetSpec(name=net.name, klass=net.klass, pins=net_pins,
                            constraints=dict(net.constraints)))

    # Port arrows live at the page frame margin, not at a fixed 0.3.  Only
    # all-digital pages get the wide native port band; analog page geometry
    # must stay byte-identical to the frozen natives.
    def _digital_kind(kind: str) -> bool:
        k = str(kind)
        return (k in GATE_KINDS
                or k.startswith("DFF")
                or k in ("JKFF", "TFF", "LATCH", "DLatch", "DFFPR",
                         "DFFPRN", "SR", "TG"))

    digital = bool(nets) and (
        all(net.klass in ("digital", "power", "ground", "nc") for net in nets)
        or (bool(sheet.components) and all(
            _digital_kind(component.kind) for component in sheet.components))
    ) and sum(1 for component in sheet.components
              if _digital_kind(component.kind)) >= 4
    page_margin = 0.30
    explicit_frame = False
    for page in (placement_data.get("pages") or []):
        if not isinstance(page, Mapping):
            continue
        if (str(page.get("id")) == str(sheet.id)
                or str(page.get("sheet")) == str(sheet.id)):
            raw_margin = page.get("margin")
            if raw_margin is not None:
                try:
                    page_margin = float(raw_margin)
                    explicit_frame = True
                except (TypeError, ValueError):
                    pass
            break

    # Bounds: declared sheet size is authoritative; content only expands it when
    # the placement genuinely overflows the page (no artificial margin inflation).
    size = sheet_sizes.get(sheet.id)
    if isinstance(size, Mapping):
        width = float(size.get("w", size.get("width", 0.0)) or 0.0)
        height = float(size.get("h", size.get("height", 0.0)) or 0.0)
    else:
        width = height = 0.0
    content: Rect | None = None
    if content_rects:
        content = content_rects[0]
        for rect in content_rects[1:]:
            content = content.union(rect)
    if width > 0.0 and height > 0.0:
        # Paginated placements carry an explicit page frame margin: wires must
        # stay inside the plotted frame; only the port arrows sit on the
        # margin itself. Legacy placements (no ``pages`` entry, e.g. the route
        # probe fixtures) keep the historical full-sheet bounds.
        inner_x0 = min(page_margin, width / 2.0) if explicit_frame else 0.0
        inner_y0 = min(page_margin, height / 2.0) if explicit_frame else 0.0
        bounds = Rect(inner_x0, inner_y0,
                      width - inner_x0, height - inner_y0)
        if content is not None:
            if (content.x0 < bounds.x0 - _EPS or content.y0 < bounds.y0 - _EPS
                    or content.x1 > bounds.x1 + _EPS or content.y1 > bounds.y1 + _EPS):
                bounds = bounds.union(content)
    elif content is not None:
        bounds = content.expand(margin)
    else:
        bounds = Rect(0.0, 0.0, 4.0, 4.0)
    if bounds.width < 2.0 or bounds.height < 2.0:
        bounds = bounds.union(Rect(0.0, 0.0, max(bounds.width, 4.0),
                                   max(bounds.height, 4.0)))

    net_by_name = {net.name: net for net in nets}
    port_rows: list[dict[str, Any]] = []
    for port in (getattr(sheet, "ports", None) or []):
        entry = {
            "name": str(getattr(port, "name", "")),
            "net": str(getattr(port, "net", "")),
            "direction": str(getattr(port, "direction", "passive")),
            "side": str(getattr(port, "side", "") or ""),
            "kind": str(getattr(port, "kind", "external") or "external"),
        }
        net = net_by_name.get(entry["net"])
        if net is not None and net.pins:
            # Passive P() ports carry no explicit direction in the IR.  Infer
            # it from the driving pin so an output such as EQ is not placed on
            # the left border just because its gate sits left of page centre.
            if entry["direction"] in ("", "passive"):
                names = {str(getattr(pin, "pin", getattr(pin, "name", ""))).lower() for pin in net.pins}
                if any(name == "out" or name.startswith("out")
                       or name in ("q", "y", "z", "f", "co", "cout", "sum")
                       for name in names):
                    entry["direction"] = "out"
                elif names and all(
                        name.startswith("in") or name in
                        ("a", "b", "c", "d", "en", "clk", "ce", "rst",
                         "reset", "set", "j", "k", "t")
                        for name in names):
                    entry["direction"] = "in"
            # An output port must sit above/below/right of its *driver* pin,
            # not at the mean of every pin on the net: feedback loads (e.g. a
            # shift-stage Q feeding the next stage's D) would drag the mean
            # into the middle of the drawing and create a long return wire.
            anchor_pins = list(net.pins)
            if str(entry["direction"]).lower() in ("out", "output"):
                drivers = [pin for pin in net.pins
                           if str(getattr(pin, "pin", getattr(pin, "name", ""))).lower()
                           in ("q", "qn", "out", "y", "z", "f", "co", "cout", "sum")
                           or str(getattr(pin, "pin", getattr(pin, "name", ""))).lower().startswith("out")]
                if not drivers:
                    # 单管电路的输出端口：驱动源是输出耦合电容的外侧引脚，
                    # 或直接取自三极管/场效应管的 c/d/e/s 引脚；负载电阻引脚
                    # 不参与取均值，避免端口行落在输出线与负载顶引脚之间。
                    rail_keys = set()
                    for _net in net_by_name.values():
                        if str(getattr(_net, "klass", "")) in ("ground", "power"):
                            for _p in getattr(_net, "pins", []) or []:
                                rail_keys.add((str(getattr(_p, "ref", "")),
                                               str(getattr(_p, "pin", getattr(_p, "name", "")))))
                    _ALL_PIN_NAMES = None
                    caps = []
                    for pin in net.pins:
                        if str(getattr(components.get(pin.ref), "kind", "")) not in (
                                "C", "CAP", "CAPACITOR", "CP", "CPOL"):
                            continue
                        # 退耦/负载电容（另一端接地或电源）不是输出驱动源；
                        # 只有串联输出耦合电容的外侧引脚才代表输出端口行。
                        comp_pins = getattr(components.get(pin.ref), "pins", None) or []
                        on_rail = False
                        for cp in comp_pins:
                            cpname = str(getattr(cp, "name", getattr(cp, "pin", "")))
                            if (str(pin.ref), cpname) == (str(pin.ref),
                                                          str(getattr(pin, "pin", getattr(pin, "name", "")))):
                                continue
                            if (str(pin.ref), cpname) in rail_keys:
                                on_rail = True
                                break
                        if not on_rail:
                            caps.append(pin)
                    if caps:
                        drivers = caps
                    else:
                        trans = [pin for pin in net.pins
                                 if str(getattr(components.get(pin.ref), "kind", ""))
                                 in ("Q", "M", "J", "T", "Q_npn", "Q_pnp")]
                        if trans:
                            drivers = trans
                if drivers:
                    anchor_pins = drivers
            elif str(entry["direction"]).lower() in ("in", "input"):
                # 逻辑门网络的输入端口对齐到最靠左那一列门的引脚行（同列取
                # 最上面的引脚），使输入线先进入首列门，再由分接点向后级分支。
                min_x = min(float(pin.point.x) for pin in net.pins)
                left_pins = [pin for pin in net.pins
                             if float(pin.point.x) <= min_x + 1e-6]
                anchor_pins = [max(left_pins, key=lambda p: float(p.point.y))]
            entry["preferred_y"] = round(sum(pin.point.y for pin in anchor_pins) / len(anchor_pins), 6)
            entry["preferred_x"] = round(sum(pin.point.x for pin in anchor_pins) / len(anchor_pins), 6)
        port_rows.append(entry)
    # 并行双门共享两个输入（半加器 XOR+AND、多数表决器首级 AND+OR）：
    # 输入端口放在两门引脚行的上/下方，形成上下两条母线分接，避免两个
    # 端口都挤在门引脚行后被迫在门左侧交换上下次序产生交叉。
    _gate_kinds = {"AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
                   "TRI", "SCHMITT"}
    _in_rows = [e for e in port_rows
                if str(e.get("direction") or "").lower() in ("in", "input")]
    _in_rows_by_net = {str(e.get("net") or ""): e for e in _in_rows}
    if len(_in_rows_by_net) == 2:
        _items = list(_in_rows_by_net.items())
        _nets_pins = []
        for _n, _e in _items:
            _spec = net_by_name.get(_n)
            _ps = [p for p in (getattr(_spec, "pins", None) or [])
                   if str(getattr(components.get(p.ref), "kind", "")).upper() in _gate_kinds]
            _nets_pins.append(_ps)
        if all(len(ps) >= 2 for ps in _nets_pins):
            _sets = [{str(p.ref) for p in ps} for ps in _nets_pins]
            if len(_sets[0] & _sets[1]) >= 2:
                _ys = [float(p.point.y) for ps in _nets_pins for p in ps]
                _items[0][1]["preferred_y"] = round(max(_ys) + 0.75, 6)
                _items[1][1]["preferred_y"] = round(min(_ys) - 0.75, 6)
    # 惠斯通电桥：两个输出端口取自左右电阻臂中点；左侧中点输出改从左边框
    # 引出，避免长线绕过右臂与供电轨交叉。
    _nets_by_name = {n.name: n for n in nets}
    _tap_outs = []
    for _e in port_rows:
        if str(_e.get("direction") or "").lower() not in ("out", "output"):
            continue
        _n = _nets_by_name.get(str(_e.get("net") or ""))
        if _n is None or len(_n.pins) != 3:
            continue
        if all(str(getattr(components.get(p.ref), "kind", "")).upper() in ("R", "RES", "RESISTOR")
               for p in _n.pins):
            _tap_outs.append(_e)
    if len(_tap_outs) >= 2:
        _tap_outs.sort(key=lambda e: float(e.get("preferred_x") or 0.0))
        for _i, _e in enumerate(_tap_outs):
            _e["side"] = "left" if _i == 0 else "right"
    return SheetModel(sheet_id=sheet.id, components=components, pins=pins,
                      nets=nets, bodies=bodies, bounds=bounds,
                      page_margin=page_margin,
                      page_width=width, page_height=height,
                      digital=digital,
                      constraints=[dict(item) for item in
                                   (getattr(sheet, "constraints", None) or [])],
                      ports=port_rows)


__all__ = [
    "PinGeom", "ComponentGeom", "NetSpec", "SheetModel", "SymbolRegistry",
    "normalize_design", "design_from_dict", "build_sheet_model",
    "transform_point", "transform_vector",
]
