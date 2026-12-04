#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — PageIR / 自动分页 / 跨页端口 / 标记归属。

本模块是 **页级 IR 的唯一入口**（v3 契约 §2/§3）。依赖方向：

    pages → ir/geometry         （不 import place/route/label/render）

因此 place 既可以把分页委托给 :func:`paginate`，也可以在 place 侧产出同构
PageIR dict 交给 :func:`pages_from_placement`；本模块两种都接受，不反咬
place/route/render 的公共签名。

公共 API
--------
``PageIR``
    页级 IR：``id/sheet/w/h/margin/frame/title_block/poses/wires/junctions/
    labels/net_labels/ports/components/symbols``（契约 §3），另带 markers /
    blocks / bands / overflow / warnings / placement_source。
``PagePort``
    页端口。跨页/跨 sheet 的名网端口是同一个逻辑对象：同名 + ``peers`` 给出
    对端页 id；``kind`` ∈ external/interpage/inter-sheet/rail。
``normalize_pagination(config)``
    分页配置（与 place.config 同口径的超集；输入只读，返回全新 dict）。
``resolve_style(styles)`` → ``ir.StyleSpec``
``paginate(design, symbols=None, styles=None, config=None)`` → ``list[PageIR]``
    独立兜底分页：按电气连通组 → 行 → 页；单页只是 ``pages`` 长度 1。
    30 级链 / 48 件图都会自动出多页（内容超页就切，不靠“块数阈值”逃避）。
``pages_from_placement(design, placement, ...)`` → ``list[PageIR]``
    吃 place 的 Placement dict（v2：``poses/page_of/pages/sheet_sizes``；
    v3：``pages[i]`` 已含页内 ``poses``）或 PageIR dict 列表。
``build_pages(design, placement=None, ...)`` → ``list[PageIR]``
    统一入口：有 placement 用 placement，否则 paginate；最后补端口链与 marker。
``attach_pages(design, pages)``
    把编译出的页列表挂到 ``Design.pages``（永远是 list，单页也是 list）。
``port_index(pages)`` / ``marker_index(pages)`` / ``validate_page_ir(pages)``
    跨页端口与 marker 的可追踪性检查。

坐标：格（cell），y 轴向上，页内坐标相对页左下角。分页与页尺寸完全由
配置/固定 PageSpec 决定，确定性（同输入同输出、无哈希随机）。
"""
from __future__ import annotations

import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .geometry import EPS, Point, Rect
from .ir import (DIRECTIONS, MARKER_KINDS, PAGE_FRAMES, PORT_SIDES, Component,
                 Design, Marker, Net, Port, Sheet, StyleSpec)

# ---------------------------------------------------------------------------
# 分页配置（place.config 的超集；不 import place，避免依赖倒置）
# ---------------------------------------------------------------------------
PAGINATION_DEFAULTS: dict[str, Any] = {
    "page": {"w": 10.0, "h": 14.0},
    "min_sheet": {"w": 3.0, "h": 2.0},
    "margin": 0.5,          # 页内容到页边的留白
    "rail_band": 0.75,      # 页顶/页底电源轨带宽
    "grid": 0.5,            # 落位栅格
    "gap": 1.0,             # 器件 bbox 最小净空
    "pitch": 2.0,           # 器件中心间距基准（与 place.config 同口径）
    "pagination": "auto",   # auto | off
    "max_pages": 16,
    "pagination_min_blocks": 1,   # 兼容 place 配置；auto 下仅在无溢出时有关
    "page_tolerance": 0.5,
    "cell_cm": 1.0,
    "mirror_axis": "x",
    "fallback_size": [1.0, 1.0],
    "source_kinds": ("V", "VAC", "I", "VREF", "BATTERY"),
    "power_names": ("VCC", "VDD", "VBAT", "V+", "AVDD", "DVDD"),
    "ground_names": ("GND", "AGND", "DGND", "VSS", "0"),
    "page_ports_include_rails": False,
}

_NESTED_KEYS = ("page", "min_sheet")


def normalize_pagination(config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """合并默认分页配置并校验；返回全新 dict（不改调用方对象）。"""
    cfg: dict[str, Any] = {}
    for key, value in PAGINATION_DEFAULTS.items():
        cfg[key] = dict(value) if isinstance(value, Mapping) else value
    for key, value in dict(config or {}).items():
        if key in _NESTED_KEYS and isinstance(value, Mapping):
            merged = dict(cfg.get(key) or {})
            merged.update(dict(value))
            cfg[key] = merged
        else:
            cfg[key] = value
    for key in ("page", "min_sheet"):
        box = cfg[key]
        if float(box.get("w", 0)) <= 0 or float(box.get("h", 0)) <= 0:
            raise ValueError("pagination.%s must have positive w/h, got %r"
                             % (key, box))
    for key in ("margin", "rail_band", "grid", "gap", "page_tolerance"):
        if float(cfg[key]) < 0:
            raise ValueError("pagination.%s must be >= 0, got %r"
                             % (key, cfg[key]))
    if float(cfg["pitch"]) <= 0:
        raise ValueError("pagination.pitch must be > 0, got %r" % (cfg["pitch"],))
    if str(cfg["pagination"]) not in ("auto", "off"):
        raise ValueError("pagination.pagination must be 'auto' or 'off'")
    if int(cfg["max_pages"]) < 1:
        raise ValueError("pagination.max_pages must be >= 1")
    if int(cfg["pagination_min_blocks"]) < 1:
        raise ValueError("pagination.pagination_min_blocks must be >= 1")
    if str(cfg["mirror_axis"]) not in ("x", "y"):
        raise ValueError("pagination.mirror_axis must be 'x' or 'y'")
    size = list(cfg["fallback_size"])
    if len(size) != 2 or float(size[0]) <= 0 or float(size[1]) <= 0:
        raise ValueError("pagination.fallback_size must be [w, h] > 0, got %r"
                         % (size,))
    return cfg


# ---------------------------------------------------------------------------
# 样式
# ---------------------------------------------------------------------------
def resolve_style(styles: Any = None, spec: Mapping[str, Any] | None = None,
                  config: Mapping[str, Any] | None = None) -> StyleSpec:
    """把 Design.styles / spec["styles"] / StyleSpec 归一成 StyleSpec。"""
    base = StyleSpec.from_mapping(styles)
    overrides: dict[str, Any] = {}
    if isinstance(spec, Mapping):
        for key in ("theme", "page", "grid", "font_family", "font_size_pt",
                    "wire_width_pt", "symbol_width_pt", "title_block",
                    "cell_cm", "page_size"):
            if key in spec:
                overrides[key] = spec[key]
    if config is not None:
        cfg = dict(config)
        if "cell_cm" in cfg:
            overrides.setdefault("cell_cm", cfg["cell_cm"])
        if "grid" in cfg:
            overrides.setdefault("grid", cfg["grid"])
    if not overrides:
        return base
    merged = base.as_dict()
    merged.update(overrides)
    return StyleSpec.from_mapping(merged)


def _as_style(styles: Any) -> StyleSpec:
    if isinstance(styles, StyleSpec):
        return styles
    return StyleSpec.from_mapping(styles)


# ---------------------------------------------------------------------------
# PagePort
# ---------------------------------------------------------------------------
PORT_KINDS = ("external", "interpage", "inter-sheet", "rail")


@dataclass
class PagePort:
    """页端口：跨页/跨 sheet 的同名端口是同一个逻辑对象（peers 指对端页）。"""

    name: str
    net: str
    direction: str = "passive"
    side: str = "right"
    page: str = ""
    sheet: str = ""
    kind: str = "external"
    peers: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("PagePort.name must be non-empty")
        if not self.net:
            raise ValueError("PagePort.net must be non-empty")
        if self.direction not in DIRECTIONS:
            raise ValueError("PagePort.direction %r not in %s"
                             % (self.direction, sorted(DIRECTIONS)))
        if self.side not in PORT_SIDES:
            raise ValueError("PagePort.side %r not in %s"
                             % (self.side, sorted(PORT_SIDES)))
        if self.kind not in PORT_KINDS:
            raise ValueError("PagePort.kind %r not in %s"
                             % (self.kind, list(PORT_KINDS)))
        self.peers = sorted({str(p) for p in (self.peers or []) if str(p) != self.page})

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "net": self.net, "direction": self.direction,
                "side": self.side, "page": self.page, "sheet": self.sheet,
                "kind": self.kind, "peers": list(self.peers)}

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "PagePort":
        return cls(name=str(data.get("name", "")), net=str(data.get("net", "")),
                   direction=str(data.get("direction", "passive")),
                   side=str(data.get("side", "right")),
                   page=str(data.get("page", "")),
                   sheet=str(data.get("sheet", "")),
                   kind=str(data.get("kind", "external")),
                   peers=list(data.get("peers") or []))


# ---------------------------------------------------------------------------
# PageIR
# ---------------------------------------------------------------------------
def _pose_dict(raw: Any) -> dict[str, Any]:
    if raw is None:
        return {"x": 0.0, "y": 0.0, "rot": 0, "mirror": 0}
    if isinstance(raw, Mapping):
        return {"x": float(raw.get("x", 0.0)), "y": float(raw.get("y", 0.0)),
                "rot": int(raw.get("rot", 0)), "mirror": int(raw.get("mirror", 0))}
    as_dict = getattr(raw, "as_dict", None)
    if callable(as_dict):
        return _pose_dict(as_dict())
    return {"x": float(getattr(raw, "x", 0.0)),
            "y": float(getattr(raw, "y", 0.0)),
            "rot": int(getattr(raw, "rot", 0)),
            "mirror": int(getattr(raw, "mirror", 0))}


def _round6(value: Any) -> float:
    return round(float(value), 6)


def _jsonable(value: Any) -> Any:
    """把 dataclass / as_dict 对象深转成 JSON 可序列化的纯 Python 值。"""
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: _jsonable(getattr(value, field.name))
                for field in dataclasses.fields(value)}
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        return _jsonable(as_dict())
    return value


def _mapping_payload(item: Any, what: str) -> dict[str, Any]:
    """序列化一条页内条目：接受 Mapping / as_dict() 对象 / dataclass。

    PageIR.blocks 可能由 place 侧传入 Block dataclass（不是 dict），v2 的
    ``dict(block)`` 会抛 TypeError；这里统一成 JSON-safe mapping。
    """
    if isinstance(item, Mapping):
        return {str(key): _jsonable(value) for key, value in item.items()}
    as_dict = getattr(item, "as_dict", None)
    if callable(as_dict):
        data = as_dict()
        if isinstance(data, Mapping):
            return {str(key): _jsonable(value) for key, value in data.items()}
    if dataclasses.is_dataclass(item) and not isinstance(item, type):
        return _jsonable(item)
    raise TypeError("PageIR.%s entry must be a mapping/as_dict/dataclass, got %r"
                    % (what, type(item).__name__))


def _pose_payload(raw: Any) -> dict[str, Any]:
    pose = _pose_dict(raw)
    return {"x": _round6(pose["x"]), "y": _round6(pose["y"]),
            "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}


@dataclass
class PageIR:
    """一页的完整 IR（v3 契约 §3）。单页是 ``pages=[one]`` 的特例。"""

    id: str = ""
    sheet: str = ""
    w: float = 10.0
    h: float = 14.0
    margin: float = 0.5
    frame: str = "box"
    title_block: dict[str, Any] = field(default_factory=dict)
    unit: str = "cell"
    number: int = 1
    total: int = 1
    poses: dict[str, dict[str, Any]] = field(default_factory=dict)
    wires: list[dict[str, Any]] = field(default_factory=list)
    junctions: list[dict[str, Any]] = field(default_factory=list)
    labels: list[dict[str, Any]] = field(default_factory=list)
    net_labels: list[dict[str, Any]] = field(default_factory=list)
    ports: list[PagePort] = field(default_factory=list)
    components: list[Component] = field(default_factory=list)
    symbols: list[dict[str, Any]] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    blocks: list[dict[str, Any]] = field(default_factory=list)
    bands: dict[str, float] = field(default_factory=dict)
    overflow: bool = False
    warnings: list[str] = field(default_factory=list)
    placement_source: str = ""
    page_spec: dict[str, Any] | None = None

    # -- geometry ---------------------------------------------------------
    @property
    def rect(self) -> Rect:
        return Rect(0.0, 0.0, float(self.w), float(self.h))

    @property
    def content_rect(self) -> Rect:
        return Rect(float(self.margin), float(self.margin),
                    float(self.w) - float(self.margin),
                    float(self.h) - float(self.margin))

    def refs(self) -> list[str]:
        return sorted(self.poses)

    def component_refs(self) -> list[str]:
        return [str(c.ref) for c in self.components]

    # -- serialization ----------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "id": self.id,
            "sheet": self.sheet,
            "w": _round6(self.w),
            "h": _round6(self.h),
            "margin": _round6(self.margin),
            "frame": self.frame,
            "title_block": dict(self.title_block),
            "unit": self.unit,
            "number": int(self.number),
            "total": int(self.total),
            "poses": {ref: _pose_payload(pose)
                      for ref, pose in sorted(self.poses.items())},
            "wires": [_mapping_payload(w, "wires") for w in self.wires],
            "junctions": [_mapping_payload(j, "junctions")
                          for j in self.junctions],
            "labels": [_mapping_payload(item, "labels") for item in self.labels],
            "net_labels": [_mapping_payload(item, "net_labels")
                           for item in self.net_labels],
            "ports": [_mapping_payload(port, "ports") for port in self.ports],
            "components": [_mapping_payload(comp, "components")
                           for comp in self.components],
            "symbols": [_symbol_payload(item) for item in self.symbols],
            "markers": [_mapping_payload(marker, "markers")
                        for marker in self.markers],
            "blocks": [_mapping_payload(block, "blocks")
                       for block in self.blocks],
            "bands": {key: _round6(value) for key, value in self.bands.items()},
            "overflow": bool(self.overflow),
            "warnings": list(self.warnings),
            "placement_source": self.placement_source,
        }
        if self.page_spec is not None:
            data["page_spec"] = dict(self.page_spec)
        return data

    @classmethod
    def from_mapping(cls, data: Any, design: Design | None = None,
                     symbols: Any = None) -> "PageIR":
        """Tolerant adapter: accepts our own dicts and place's PageIR dicts."""
        if isinstance(data, PageIR):
            return data
        if not isinstance(data, Mapping):
            raise ValueError("PageIR entry must be a mapping, got %r"
                             % (type(data).__name__,))
        raw = dict(data)
        sheet_id = str(raw.get("sheet") or (design.sheets[0].id if design else ""))
        poses: dict[str, dict[str, Any]] = {}
        for ref, pose in dict(raw.get("poses") or {}).items():
            poses[str(ref)] = _pose_dict(pose)
        components: list[Component] = []
        for item in raw.get("components") or []:
            if isinstance(item, Component):
                components.append(item)
            elif isinstance(item, Mapping):
                components.append(Component(
                    ref=str(item.get("ref", "")),
                    kind=str(item.get("kind", "")),
                    pose=_pose_value(item.get("pose")),
                    params=dict(item.get("params") or {})))
        known = {comp.ref for comp in components}
        if not components and poses:
            for ref in sorted(poses):
                comp = _design_component(design, sheet_id, ref)
                if comp is not None:
                    components.append(comp)
                    known.add(ref)
        ports: list[PagePort] = []
        for item in raw.get("ports") or []:
            if isinstance(item, PagePort):
                ports.append(item)
            elif isinstance(item, Mapping):
                ports.append(PagePort.from_mapping(item))
        markers: list[Marker] = []
        for item in raw.get("markers") or []:
            if isinstance(item, Marker):
                markers.append(item)
            elif isinstance(item, Mapping):
                markers.append(Marker.from_dict(item))
        page = cls(
            id=str(raw.get("id") or ""),
            sheet=sheet_id,
            w=float(raw.get("w", 10.0)),
            h=float(raw.get("h", 14.0)),
            margin=float(raw.get("margin", 0.5)),
            frame=str(raw.get("frame", "box")),
            title_block=dict(raw.get("title_block") or {}),
            unit=str(raw.get("unit", "cell")),
            number=int(raw.get("number", 1)),
            total=int(raw.get("total", 1)),
            poses=poses,
            wires=list(raw.get("wires") or []),
            junctions=list(raw.get("junctions") or []),
            labels=list(raw.get("labels") or []),
            net_labels=list(raw.get("net_labels") or []),
            ports=ports,
            components=components,
            symbols=list(raw.get("symbols") or []),
            markers=markers,
            blocks=list(raw.get("blocks") or []),
            bands={str(k): float(v) for k, v in dict(raw.get("bands") or {}).items()},
            overflow=bool(raw.get("overflow", False)),
            warnings=list(raw.get("warnings") or []),
            placement_source=str(raw.get("placement_source", "")),
            page_spec=dict(raw["page_spec"]) if raw.get("page_spec") else None,
        )
        for ref in sorted(poses):
            if ref in known:
                continue
            comp = _design_component(design, sheet_id, ref)
            if comp is not None:
                page.components.append(comp)
        if not page.symbols:
            page.symbols = [{"ref": comp.ref, "kind": comp.kind,
                             "pose": _pose_dict(page.poses.get(comp.ref))}
                            for comp in page.components]
        return page


def _pose_value(raw: Any) -> Any:
    from .ir import Pose
    data = _pose_dict(raw)
    return Pose(x=data["x"], y=data["y"], rot=data["rot"], mirror=data["mirror"])


def _symbol_payload(item: Any) -> dict[str, Any]:
    if isinstance(item, Mapping):
        return dict(item)
    as_dict = getattr(item, "as_dict", None)
    if callable(as_dict):
        return as_dict()
    if isinstance(item, str):
        return {"kind": item}
    return {"kind": getattr(item, "kind", "")}


def _design_component(design: Design | None, sheet_id: str,
                      ref: str) -> Component | None:
    if design is None:
        return None
    sheets = design.sheets
    sheet = None
    for candidate in sheets:
        if candidate.id == sheet_id:
            sheet = candidate
            break
    if sheet is None:
        return None
    for comp in sheet.components:
        if comp.ref == ref:
            return comp
    return None


# ---------------------------------------------------------------------------
# 几何：器件 frame（本地 bbox 经 pose 变换后的外接盒）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Frame:
    w: float
    h: float
    x0: float
    y0: float
    x1: float
    y1: float


def _spec_bbox(spec: Any) -> list[float] | None:
    if spec is None:
        return None
    raw = spec.get("bbox") if isinstance(spec, Mapping) else getattr(spec, "bbox", None)
    if raw is None:
        return None
    values = [float(v) for v in raw]
    if len(values) != 4:
        raise ValueError("symbol bbox must be [x0,y0,x1,y1], got %r" % (raw,))
    return values


def _transform_offset(x: float, y: float, rot: int, mirror: int,
                      mirror_axis: str) -> tuple[float, float]:
    """本地偏移 → 世界偏移：先镜像，再逆时针旋转（与 place.graph 同口径）。"""
    if mirror:
        if mirror_axis == "y":
            x = -x
        else:
            y = -y
    steps = (int(rot) // 90) % 4
    for _ in range(steps):
        x, y = -y, x
    return x, y


def _frame_for(comp: Component, spec: Any,
               fallback_size: Sequence[float], mirror_axis: str = "x") -> Frame:
    bbox = _spec_bbox(spec)
    if bbox is None:
        width, height = float(fallback_size[0]), float(fallback_size[1])
        bbox = [-width / 2.0, -height / 2.0, width / 2.0, height / 2.0]
    pose = _pose_dict(comp.pose)
    xs: list[float] = []
    ys: list[float] = []
    for corner in ((bbox[0], bbox[1]), (bbox[2], bbox[1]),
                   (bbox[0], bbox[3]), (bbox[2], bbox[3])):
        ox, oy = _transform_offset(corner[0], corner[1], pose["rot"],
                                   pose["mirror"], mirror_axis)
        xs.append(ox)
        ys.append(oy)
    return Frame(w=max(xs) - min(xs), h=max(ys) - min(ys),
                 x0=min(xs), y0=min(ys), x1=max(xs), y1=max(ys))


def _frame_box(pose: Mapping[str, Any], frame: Frame) -> Rect:
    x = float(pose.get("x", 0.0))
    y = float(pose.get("y", 0.0))
    return Rect(x + frame.x0, y + frame.y0, x + frame.x1, y + frame.y1)


def component_frame(comp: Component, symbols: Any,
                    fallback_size: Sequence[float] = (1.0, 1.0),
                    mirror_axis: str = "x") -> Frame:
    """Public helper: component + symbol registry → local Frame."""
    spec = _get_symbol(symbols, comp.kind)
    return _frame_for(comp, spec, fallback_size, mirror_axis)


def _get_symbol(symbols: Any, kind: str) -> Any:
    if symbols is None:
        return None
    if isinstance(symbols, Mapping):
        return symbols.get(kind)
    getter = getattr(symbols, "get", None)
    if callable(getter):
        try:
            return getter(kind)
        except (KeyError, TypeError):
            return None
    return None


# ---------------------------------------------------------------------------
# 电气结构：轨判定 / 流向 / 连通组
# ---------------------------------------------------------------------------
def _is_rail_net(net: Net, cfg: Mapping[str, Any]) -> bool:
    if net.klass in ("power", "ground"):
        return True
    upper = str(net.name).upper()
    return (upper in {str(name).upper() for name in cfg["power_names"]}
            or upper in {str(name).upper() for name in cfg["ground_names"]})


def _net_members(sheet: Sheet) -> dict[str, list[tuple[str, str]]]:
    out: dict[str, list[tuple[str, str]]] = {}
    for net in sheet.nets:
        out.setdefault(str(net.name), []).extend(
            (str(pin.component), str(pin.pin)) for pin in net.pins)
    return out


def _flow_ranks(sheet: Sheet, members: Mapping[str, list[tuple[str, str]]],
                cfg: Mapping[str, Any]) -> dict[str, int]:
    """从端口/源器件/单端网出发做 BFS 分层（确定性；轨网不传播）。"""
    rails = {net for net in members
             if _is_rail_net(sheet.net(net), cfg)}
    seeds: set[str] = set()
    for port in sheet.ports:
        if (port.net in members and port.net not in rails
                and port.direction in ("in", "bidir")):
            seeds.add(str(port.net))
    source_kinds = set(str(kind) for kind in cfg["source_kinds"])
    for comp in sheet.components:
        if comp.kind in source_kinds:
            for net in members:
                if net in rails:
                    continue
                if any(ref == comp.ref for ref, _ in members[net]):
                    seeds.add(net)
    for net, pins in members.items():
        if net not in rails and len(pins) == 1:
            seeds.add(net)
    net_rank: dict[str, int] = {net: 0 for net in sorted(seeds)}
    comp_rank: dict[str, int] = {}
    comp_nets: dict[str, list[str]] = {comp.ref: [] for comp in sheet.components}
    for net, pins in members.items():
        for ref, _pin in pins:
            if ref in comp_nets and net not in comp_nets[ref]:
                comp_nets[ref].append(net)
    for ref in comp_nets:
        comp_nets[ref].sort()
    guard = 0
    changed = True
    while changed and guard < 4096:
        changed = False
        guard += 1
        for ref in sorted(comp_nets):
            signal = [net for net in comp_nets[ref] if net not in rails]
            known = [net_rank[net] for net in signal if net in net_rank]
            if not known:
                continue
            best = min(known)
            if comp_rank.get(ref) != best:
                comp_rank[ref] = best
                changed = True
            for net in signal:
                candidate = best + 1
                old = net_rank.get(net)
                if old is None or candidate < old:
                    net_rank[net] = candidate
                    changed = True
    tail = (max(comp_rank.values()) + 1) if comp_rank else 0
    for ref in sorted(comp_nets):
        if ref in comp_rank:
            continue
        kind = None
        for comp in sheet.components:
            if comp.ref == ref:
                kind = comp.kind
                break
        comp_rank[ref] = 0 if kind in source_kinds else tail
    values = sorted(set(comp_rank.values()))
    mapping = {value: index for index, value in enumerate(values)}
    return {ref: mapping[comp_rank[ref]] for ref in comp_rank}


def _connected_groups(sheet: Sheet, members: Mapping[str, list[tuple[str, str]]],
                      ranks: Mapping[str, int],
                      cfg: Mapping[str, Any]) -> list[list[str]]:
    """按非轨网络并查集分组；组内按 (流向层, ref) 排序（链顺序=读图顺序）。"""
    refs = [comp.ref for comp in sheet.components]
    parent: dict[str, str] = {ref: ref for ref in refs}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    def union(left: str, right: str) -> None:
        ra, rb = find(left), find(right)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    rails: set[str] = set()
    for net in members:
        if _is_rail_net(sheet.net(net), cfg):
            rails.add(net)
            continue
        pins = [ref for ref, _pin in members[net] if ref in parent]
        unique = sorted(set(pins))
        for other in unique[1:]:
            union(unique[0], other)
    groups: dict[str, list[str]] = {}
    for ref in refs:
        groups.setdefault(find(ref), []).append(ref)
    ordered = [sorted(items, key=lambda ref: (ranks.get(ref, 0), ref))
               for _root, items in sorted(groups.items())]
    ordered.sort(key=lambda items: (min(ranks.get(ref, 0) for ref in items),
                                    items[0]))
    return ordered


# ---------------------------------------------------------------------------
# 行/页拼装
# ---------------------------------------------------------------------------
def _ceil_to(value: float, grid: float) -> float:
    if grid <= 0:
        return float(value)
    return round(math.ceil(float(value) / grid - 1e-9) * grid, 6)


def _floor_to(value: float, grid: float) -> float:
    if grid <= 0:
        return float(value)
    return round(math.floor(float(value) / grid + 1e-9) * grid, 6)


def _snap(value: float, grid: float) -> float:
    if grid <= 0:
        return float(value)
    return round(round(float(value) / grid) * grid, 6)


def _cell_frames(frames: Mapping[str, Frame], gap: float,
                 pitch: float) -> dict[str, Frame]:
    """把 bbox 尺寸抬到中心间距基准（pitch），用于分页容量估算与行节奏。"""
    floor = max(0.0, float(pitch) - float(gap))
    out: dict[str, Frame] = {}
    for ref, frame in frames.items():
        width = max(frame.w, floor)
        height = max(frame.h, floor)
        out[ref] = Frame(w=width, h=height, x0=0.0, y0=0.0,
                         x1=width, y1=height)
    return out


def _rows_for(refs: Sequence[str], sizes: Mapping[str, Frame], gap: float,
              width_limit: float) -> list[list[str]]:
    rows: list[list[str]] = []
    current: list[str] = []
    width = 0.0
    for ref in refs:
        need = sizes[ref].w if not current else gap + sizes[ref].w
        if current and width + need > width_limit + EPS:
            rows.append(current)
            current = [ref]
            width = sizes[ref].w
        else:
            current.append(ref)
            width += need
    if current:
        rows.append(current)
    return rows


def _rows_height(rows: Sequence[Sequence[str]], sizes: Mapping[str, Frame],
                 gap: float) -> float:
    if not rows:
        return 0.0
    total = 0.0
    for index, row in enumerate(rows):
        total += max(sizes[ref].h for ref in row)
        if index:
            total += gap
    return total


def _row_width(row: Sequence[str], sizes: Mapping[str, Frame], gap: float) -> float:
    if not row:
        return 0.0
    return sum(sizes[ref].w for ref in row) + gap * (len(row) - 1)


@dataclass
class _Candidate:
    rows: list[list[str]]
    refs: list[str]
    width: float
    height: float
    exclusive: bool = False
    overflow: bool = False


def _split_rows(rows: Sequence[Sequence[str]], sizes: Mapping[str, Frame],
                gap: float, height_limit: float) -> list[list[list[str]]]:
    """先按页高贪心切，再把行均分到各页（避免末页只剩一行）。"""
    if not rows:
        return []
    greedy: list[list[list[str]]] = []
    current: list[list[str]] = []
    height = 0.0
    for row in rows:
        row_height = max(sizes[ref].h for ref in row)
        need = row_height if not current else gap + row_height
        if current and height + need > height_limit + EPS:
            greedy.append(current)
            current = [list(row)]
            height = row_height
        else:
            current.append(list(row))
            height += need
    if current:
        greedy.append(current)
    if len(greedy) <= 1:
        return greedy
    # 均分：总高 / 页数 为目标，逐页吃到接近目标高度为止（同时不超页高）。
    total_height = _rows_height(rows, sizes, gap)
    pages = len(greedy)
    target = total_height / float(pages)
    balanced: list[list[list[str]]] = []
    current = []
    height = 0.0
    remaining_pages = pages
    for index, row in enumerate(rows):
        row_height = max(sizes[ref].h for ref in row)
        need = gap + row_height if current else row_height
        rows_left = len(rows) - index
        must_break = (current and remaining_pages > 1 and
                      (height + need > height_limit + EPS or
                       height + need > target + EPS))
        can_break = rows_left >= remaining_pages
        if must_break and can_break:
            balanced.append(current)
            current = []
            height = 0.0
            remaining_pages -= 1
            need = row_height
        current.append(list(row))
        height += need
    if current:
        balanced.append(current)
    return balanced


def _candidates(groups: Sequence[Sequence[str]], sizes: Mapping[str, Frame],
                gap: float, content_w: float,
                content_h: float) -> list[_Candidate]:
    out: list[_Candidate] = []
    for group in groups:
        rows = _rows_for(group, sizes, gap, content_w)
        chunks = _split_rows(rows, sizes, gap, content_h)
        if len(chunks) <= 1:
            width = max((_row_width(row, sizes, gap) for row in rows), default=0.0)
            height = _rows_height(rows, sizes, gap)
            out.append(_Candidate(rows=[list(row) for row in rows],
                                  refs=list(group), width=width, height=height,
                                  overflow=width > content_w + EPS
                                  or height > content_h + EPS))
            continue
        for chunk in chunks:
            width = max((_row_width(row, sizes, gap) for row in chunk), default=0.0)
            height = _rows_height(chunk, sizes, gap)
            out.append(_Candidate(rows=chunk,
                                  refs=[ref for row in chunk for ref in row],
                                  width=width, height=height, exclusive=True,
                                  overflow=width > content_w + EPS))
    return out


def _pack(candidates: Sequence[_Candidate], content_h: float,
          gap: float) -> list[list[_Candidate]]:
    pages: list[list[_Candidate]] = []
    current: list[_Candidate] = []
    height = 0.0
    for candidate in candidates:
        if candidate.exclusive:
            # 长链切出来的子页独占一页，不与其他组混排。
            if current:
                pages.append(current)
                current = []
                height = 0.0
            pages.append([candidate])
            continue
        need = candidate.height if not current else gap + candidate.height
        if current and height + need > content_h + EPS:
            pages.append(current)
            current = [candidate]
            height = candidate.height
        else:
            current.append(candidate)
            height += need
    if current:
        pages.append(current)
    return pages or [[]]


def _merge_overflow(pages: list[list[_Candidate]], max_pages: int,
                    content_h: float, gap: float) -> tuple[list[list[_Candidate]], list[str]]:
    if len(pages) <= max_pages:
        return pages, []
    kept = pages[:max_pages]
    dropped = [candidate for page in pages[max_pages:] for candidate in page]
    kept[-1] = list(kept[-1]) + dropped
    warnings = ["pages exceed max_pages=%d; %d component group(s) merged into last page"
                % (max_pages, len(dropped))]
    return kept, warnings


def _layout_rows(rows: Sequence[Sequence[str]], frames: Mapping[str, Frame],
                 sizes: Mapping[str, Frame], gap: float, grid: float,
                 margin: float, band: float,
                 fixed_box: tuple[float, float] | None,
                 min_sheet: tuple[float, float]
                 ) -> tuple[dict[str, dict[str, Any]], float, float, bool,
                            list[dict[str, Any]], Rect]:
    """把行排成页内坐标（相对页左下角），返回 poses/页尺寸/溢出/行块/内容盒。"""
    placements: dict[str, dict[str, Any]] = {}
    cursor_y = 0.0
    row_local: list[tuple[list[str], Rect]] = []
    for row in rows:
        row_h = max(sizes[ref].h for ref in row) if row else 0.0
        cursor_x = 0.0
        boxes: list[Rect] = []
        for ref in row:
            frame = frames[ref]
            cell = sizes[ref]
            # 器件在 cell 内居中（cell 由 pitch 抬过，实际 bbox 更小）。
            box_x0 = cursor_x + (cell.w - frame.w) / 2.0
            box_y0 = cursor_y - row_h + (row_h - frame.h) / 2.0
            box = Rect(box_x0, box_y0, box_x0 + frame.w, box_y0 + frame.h)
            placements[ref] = {"x": box.x0 - frame.x0, "y": box.y0 - frame.y0,
                               "rot": 0, "mirror": 0}
            boxes.append(box)
            cursor_x += cell.w + gap
        if boxes:
            row_box = boxes[0]
            for box in boxes[1:]:
                row_box = row_box.union(box)
            row_local.append((list(row), row_box))
        cursor_y -= row_h + gap
    if placements:
        for ref in placements:
            placements[ref] = {"x": _snap(placements[ref]["x"], grid),
                               "y": _snap(placements[ref]["y"], grid),
                               "rot": 0, "mirror": 0}

    def content_of() -> Rect:
        if not placements:
            return Rect(0.0, 0.0, 0.0, 0.0)
        return Rect(
            min(placements[ref]["x"] + frames[ref].x0 for ref in placements),
            min(placements[ref]["y"] + frames[ref].y0 for ref in placements),
            max(placements[ref]["x"] + frames[ref].x1 for ref in placements),
            max(placements[ref]["y"] + frames[ref].y1 for ref in placements))

    content = content_of()
    if fixed_box is not None:
        width, height = float(fixed_box[0]), float(fixed_box[1])
        # 顶点对齐：内容顶边不超过上轨带下沿（floor 保证不越界），空余留在页底。
        dx = _ceil_to(margin - content.x0, grid)
        dy = _floor_to((height - margin - band) - content.y1, grid)
    else:
        dx = _ceil_to(margin - content.x0, grid)
        dy = _ceil_to((margin + band) - content.y0, grid)
    for ref in placements:
        placements[ref] = {"x": _round6(placements[ref]["x"] + dx),
                           "y": _round6(placements[ref]["y"] + dy),
                           "rot": 0, "mirror": 0}
    content = content_of()
    if fixed_box is not None:
        overflow = (content.x0 < margin - EPS
                    or content.y0 < margin + band - EPS
                    or content.x1 > width - margin + EPS
                    or content.y1 > height - margin - band + EPS
                    or content.width > width - 2.0 * margin + EPS
                    or content.height > height - 2.0 * margin - 2.0 * band + EPS)
    else:
        width = max(float(min_sheet[0]), content.x1 + margin)
        height = max(float(min_sheet[1]), content.y1 + margin + band)
        overflow = False
    width = _round6(width)
    height = _round6(height)
    blocks: list[dict[str, Any]] = []
    for index, (refs, box) in enumerate(row_local):
        boxes = [_frame_box(placements[ref], frames[ref]) for ref in refs]
        world = boxes[0]
        for other in boxes[1:]:
            world = world.union(other)
        blocks.append({"id": "r%d" % (index + 1), "kind": "row",
                       "refs": list(refs),
                       "rect": [_round6(world.x0), _round6(world.y0),
                                _round6(world.x1), _round6(world.y1)]})
    return placements, width, height, overflow, blocks, content


# ---------------------------------------------------------------------------
# 标题栏 / 页框
# ---------------------------------------------------------------------------
def _frame_for_style(sheet: Sheet, style: StyleSpec) -> str:
    if sheet.page is not None:
        return sheet.page.frame
    return "exam" if style.theme == "exam" else "box"


def build_title_block(sheet: Sheet, style: StyleSpec, number: int, total: int,
                      sheet_index: int = 1, sheet_total: int = 1,
                      overrides: Mapping[str, Any] | None = None
                      ) -> dict[str, Any]:
    title = dict(style.title_block)
    if sheet.page is not None:
        title.update(dict(sheet.page.title_block))
    title.update(dict(overrides or {}))
    title.setdefault("sheet", sheet.id)
    title.setdefault("sheet_index", int(sheet_index))
    title.setdefault("sheet_total", int(sheet_total))
    title.setdefault("page", int(number))
    title.setdefault("pages", int(total))
    return title


# ---------------------------------------------------------------------------
# 单 sheet 分页
# ---------------------------------------------------------------------------
def _pages_for_sheet(sheet: Sheet, symbols: Any, style: StyleSpec,
                     cfg: Mapping[str, Any], sheet_index: int,
                     sheet_total: int) -> list[PageIR]:
    fallback = tuple(float(v) for v in cfg["fallback_size"])
    mirror_axis = str(cfg["mirror_axis"])
    frames: dict[str, Frame] = {}
    for comp in sheet.components:
        frames[comp.ref] = _frame_for(comp, _get_symbol(symbols, comp.kind),
                                      fallback, mirror_axis)
    members = _net_members(sheet)
    ranks = _flow_ranks(sheet, members, cfg)
    groups = _connected_groups(sheet, members, ranks, cfg)

    fixed = sheet.page
    if fixed is not None:
        page_w, page_h = float(fixed.w), float(fixed.h)
        margin = float(fixed.margin)
        grid = float(style.grid)
        frame = fixed.frame
    else:
        page_w, page_h = style.page_cells()
        margin = float(cfg["margin"])
        grid = float(style.grid) if float(style.grid) > 0 else float(cfg["grid"])
        frame = "exam" if style.theme == "exam" else "box"
    band = float(cfg["rail_band"])
    gap = float(cfg["gap"])
    sizes = _cell_frames(frames, gap, float(cfg["pitch"]))
    slack = grid if grid > 0 else 0.0
    content_w = max(1.0, page_w - 2.0 * margin - slack)
    content_h = max(1.0, page_h - 2.0 * margin - 2.0 * band - slack)
    min_sheet = (float(cfg["min_sheet"]["w"]), float(cfg["min_sheet"]["h"]))

    pages_rows: list[list[list[str]]] = []
    warnings: list[str] = []
    if str(cfg["pagination"]) == "off":
        rows: list[list[str]] = []
        for group in groups:
            rows.extend(_rows_for(group, sizes, gap, content_w))
        pages_rows = [rows]
    else:
        candidates = _candidates(groups, sizes, gap, content_w, content_h)
        packed = _pack(candidates, content_h, gap)
        packed, merge_warnings = _merge_overflow(packed, int(cfg["max_pages"]),
                                                 content_h, gap)
        warnings.extend(merge_warnings)
        for page in packed:
            pages_rows.append([list(row) for candidate in page
                               for row in candidate.rows])

    if not pages_rows:
        pages_rows = [[]]
    total = len(pages_rows)
    multi = total > 1
    out: list[PageIR] = []
    for index, rows in enumerate(pages_rows):
        page_id = (str(sheet.id) if total == 1
                   else "%s:p%d" % (sheet.id, index + 1))
        fixed_box = (page_w, page_h) if (fixed is not None or multi) else None
        poses, width, height, overflow, blocks, content = _layout_rows(
            rows, frames, sizes, gap, grid, margin, band, fixed_box, min_sheet)
        refs = [ref for row in rows for ref in row]
        page = PageIR(
            id=page_id, sheet=str(sheet.id), w=width, h=height, margin=margin,
            frame=frame,
            title_block={},
            number=index + 1, total=total, poses=poses,
            components=[sheet.component(ref) for ref in refs],
            symbols=[{"ref": ref, "kind": sheet.component(ref).kind,
                      "pose": _pose_dict(poses[ref])} for ref in refs],
            blocks=blocks,
            bands={"top": round(height - margin - band / 2.0, 6),
                   "bottom": round(margin + band / 2.0, 6),
                   "left": round(margin, 6),
                   "right": round(width - margin, 6)},
            overflow=bool(overflow),
            warnings=list(warnings),
            placement_source="paginate",
        )
        page.title_block = build_title_block(
            sheet, style, index + 1, total, sheet_index, sheet_total,
            overrides=page.title_block)
        if fixed is not None:
            page.page_spec = fixed.as_dict()
        if overflow:
            page.warnings.append("page %s content exceeds page capacity" % page_id)
        out.append(page)
    return out


# ---------------------------------------------------------------------------
# 公共分页入口
# ---------------------------------------------------------------------------
def paginate(design: Design | Sheet,
             symbols: Any = None, styles: Any = None,
             config: Mapping[str, Any] | None = None) -> list[PageIR]:
    """独立兜底分页：DesignIR/Sheet + 符号注册表 → list[PageIR]。

    单页图也是 list（长度 1）；多页按 ``<sheet>:p<N>`` 命名。不依赖 place。
    """
    cfg = normalize_pagination(config)
    style = _as_style(styles) if styles is not None else (
        design.style() if isinstance(design, Design) else StyleSpec())
    if isinstance(design, Sheet):
        return _pages_for_sheet(design, symbols, style, cfg, 1, 1)
    if not isinstance(design, Design):
        raise TypeError("paginate expects schc.ir.Design/Sheet, got %r"
                        % (type(design).__name__,))
    out: list[PageIR] = []
    sheet_total = len(design.sheets)
    for index, sheet in enumerate(design.sheets):
        out.extend(_pages_for_sheet(sheet, symbols, style, cfg,
                                    index + 1, sheet_total))
    return out or [PageIR(id="main", sheet="main")]


# ---------------------------------------------------------------------------
# 吃 place 的 Placement / PageIR dict
# ---------------------------------------------------------------------------
def _placement_pages(placement: Any) -> list[dict[str, Any]]:
    if isinstance(placement, PageIR):
        return [placement.as_dict()]
    if isinstance(placement, Mapping):
        raw = placement.get("pages")
        if isinstance(raw, list):
            return [_page_entry_dict(item) for item in raw]
        return []
    if isinstance(placement, (list, tuple)):
        return [_page_entry_dict(item) for item in placement]
    raise TypeError("placement must be a mapping/list of pages, got %r"
                    % (type(placement).__name__,))


def _page_entry_dict(item: Any) -> dict[str, Any]:
    if isinstance(item, PageIR):
        return item.as_dict()
    if isinstance(item, Mapping):
        return dict(item)
    raise TypeError("placement page entry must be a mapping, got %r"
                    % (type(item).__name__,))


def pages_from_placement(design: Design, placement: Any, symbols: Any = None,
                         styles: Any = None,
                         config: Mapping[str, Any] | None = None) -> list[PageIR]:
    """把 place 的 Placement/PageIR dict 归一成 list[PageIR]（不丢页/件）。"""
    if not isinstance(design, Design):
        raise TypeError("pages_from_placement expects schc.ir.Design")
    cfg = normalize_pagination(config)
    style = _as_style(styles) if styles is not None else design.style()
    raw_pages = _placement_pages(placement)
    poses_by_ref: dict[str, dict[str, Any]] = {}
    if isinstance(placement, Mapping):
        for ref, pose in dict(placement.get("poses") or {}).items():
            poses_by_ref[str(ref)] = _pose_dict(pose)
        sizes = dict(placement.get("sheet_sizes") or {})
    else:
        sizes = {}

    sheet_by_id = {str(sheet.id): sheet for sheet in design.sheets}
    out: list[PageIR] = []
    if not raw_pages:
        # 单页 Placement（无 pages）：每个 sheet 一页。
        for index, sheet in enumerate(design.sheets):
            refs = [comp.ref for comp in sheet.components]
            page_poses: dict[str, dict[str, Any]] = {}
            for comp in sheet.components:
                page_poses[comp.ref] = (poses_by_ref.get(comp.ref)
                                        or _pose_dict(comp.pose))
            page_id = str(sheet.id)
            out.append(_page_from_place_entry(
                design, sheet, page_id,
                {"w": float(sizes.get(page_id, {}).get("w",
                                                       cfg["page"]["w"])),
                 "h": float(sizes.get(page_id, {}).get("h",
                                                       cfg["page"]["h"])),
                 "refs": refs, "poses": page_poses}, style, cfg,
                number=1, total=1, sheet_total=len(design.sheets),
                sheet_index=index + 1))
        return _finalize(design, out, cfg)

    sheet_total = len(design.sheets)

    def resolve_sheet(entry: Mapping[str, Any]) -> Sheet:
        sheet_id = str(entry.get("sheet") or "")
        sheet = sheet_by_id.get(sheet_id)
        if sheet is None and design.sheets:
            return design.sheets[0]
        if sheet is None:
            raise ValueError("placement page %r references missing sheet %r"
                             % (entry.get("id"), sheet_id))
        return sheet

    per_sheet_total: dict[str, int] = {}
    for entry in raw_pages:
        sheet = resolve_sheet(entry)
        per_sheet_total[sheet.id] = per_sheet_total.get(sheet.id, 0) + 1
    counters: dict[str, int] = {}
    for entry in raw_pages:
        page_id = str(entry.get("id") or "")
        sheet = resolve_sheet(entry)
        sheet_id = str(sheet.id)
        sheet_index = [s.id for s in design.sheets].index(sheet.id) + 1
        counters[sheet_id] = counters.get(sheet_id, 0) + 1
        total_for_sheet = per_sheet_total.get(sheet_id, 1)
        full = PageIR.from_mapping(entry, design=design, symbols=symbols)
        refs = (sorted(full.poses) or [str(r) for r in entry.get("refs") or []]
                or [str(comp.ref) for comp in full.components])
        poses = dict(full.poses)
        for ref in refs:
            if ref not in poses:
                if ref in (entry.get("poses") or {}):
                    poses[ref] = _pose_dict(entry["poses"][ref])
                elif ref in poses_by_ref:
                    poses[ref] = poses_by_ref[ref]
                else:
                    comp = _design_component(design, sheet.id, ref)
                    poses[ref] = _pose_dict(comp.pose if comp is not None else None)
        size = sizes.get(page_id) or sizes.get(sheet.id) or {}
        w = float(entry.get("w", size.get("w", cfg["page"]["w"])))
        h = float(entry.get("h", size.get("h", cfg["page"]["h"])))
        if full.page_spec:
            w = float(full.page_spec.get("w", w))
            h = float(full.page_spec.get("h", h))
        page = _page_from_place_entry(
            design, sheet,
            page_id or (sheet.id if total_for_sheet == 1
                        else "%s:p%d" % (sheet.id, counters[sheet_id])),
            {"w": w, "h": h, "refs": refs, "poses": poses, "entry": entry},
            style, cfg,
            number=int(entry.get("number", counters[sheet_id])),
            total=int(entry.get("total", total_for_sheet)),
            sheet_total=sheet_total, sheet_index=sheet_index)
        page.wires = list(entry.get("wires") or [])
        page.junctions = list(entry.get("junctions") or [])
        page.labels = list(entry.get("labels") or [])
        page.net_labels = list(entry.get("net_labels") or [])
        if full.ports:
            page.ports = list(full.ports)
        if full.markers:
            page.markers = list(full.markers)
        if full.blocks:
            page.blocks = list(full.blocks)
        if full.bands:
            page.bands = dict(full.bands)
        if not page.components and full.components:
            page.components = list(full.components)
        if not page.symbols and full.symbols:
            page.symbols = list(full.symbols)
        page.overflow = bool(full.overflow or entry.get("overflow", False))
        page.warnings = list(page.warnings) + list(full.warnings)
        out.append(page)
    return _finalize(design, out, cfg)


def _page_from_place_entry(design: Design, sheet: Sheet, page_id: str,
                           entry: Mapping[str, Any], style: StyleSpec,
                           cfg: Mapping[str, Any], number: int, total: int,
                           sheet_total: int = 1, sheet_index: int = 1) -> PageIR:
    refs = [str(ref) for ref in entry.get("refs") or []]
    poses = {ref: _pose_dict(entry.get("poses", {}).get(ref))
             for ref in refs if ref in (entry.get("poses") or {})}
    for ref in refs:
        poses.setdefault(ref, _pose_dict(None))
    if sheet.page is not None:
        margin = float(sheet.page.margin)
        frame = sheet.page.frame
        page_spec = sheet.page.as_dict()
    else:
        margin = float(cfg["margin"])
        frame = _frame_for_style(sheet, style)
        page_spec = None
    w = float(entry.get("w", cfg["page"]["w"]))
    h = float(entry.get("h", cfg["page"]["h"]))
    band = float(cfg["rail_band"])
    page = PageIR(
        id=str(page_id), sheet=str(sheet.id), w=w, h=h, margin=margin,
        frame=frame, number=int(number), total=int(total), poses=poses,
        components=[sheet.component(ref) for ref in refs],
        symbols=[{"ref": ref, "kind": sheet.component(ref).kind,
                  "pose": _pose_dict(poses[ref])} for ref in refs],
        bands={"top": round(h - margin - band / 2.0, 6),
               "bottom": round(margin + band / 2.0, 6),
               "left": round(margin, 6),
               "right": round(w - margin, 6)},
        overflow=bool(entry.get("overflow", False)),
        placement_source="placement",
        page_spec=page_spec,
    )
    page.title_block = build_title_block(
        sheet, style, int(number), int(total), sheet_index, sheet_total,
        overrides=entry.get("title_block"))
    return page


# ---------------------------------------------------------------------------
# 标记 / 端口：全局归属与链接
# ---------------------------------------------------------------------------
def _page_index(pages: Sequence[PageIR]) -> tuple[dict[str, PageIR], list[str]]:
    index: dict[str, PageIR] = {}
    order: list[str] = []
    for page in pages:
        if page.id in index:
            raise ValueError("duplicate page id %r" % (page.id,))
        index[page.id] = page
        order.append(page.id)
    return index, order


def _pages_by_sheet(pages: Sequence[PageIR]) -> dict[str, list[PageIR]]:
    out: dict[str, list[PageIR]] = {}
    for page in pages:
        out.setdefault(str(page.sheet), []).append(page)
    for sheet_id in out:
        out[sheet_id].sort(key=lambda page: (int(page.number), page.id))
    return out


def _net_pin_pages(design: Design, pages: Sequence[PageIR]) -> dict[str, list[str]]:
    """net → 有序页 id 列表（该 net 的引脚落在哪些页；跨 sheet 按设计顺序）。"""
    page_of_ref: dict[tuple[str, str], str] = {}
    page_order: dict[str, int] = {}
    for position, page in enumerate(pages):
        page_order[page.id] = position
        for comp in page.components:
            page_of_ref[(str(page.sheet), str(comp.ref))] = page.id
    found: dict[str, set[str]] = {}
    for sheet in design.sheets:
        for net in sheet.nets:
            for pin in net.pins:
                page_id = page_of_ref.get((str(sheet.id), str(pin.component)))
                if page_id is not None:
                    found.setdefault(str(net.name), set()).add(page_id)
    return {net: sorted(ids, key=lambda pid: page_order.get(pid, 0))
            for net, ids in sorted(found.items())}


def _rail_name(name: str) -> bool:
    upper = str(name).strip().upper()
    powers = {str(item).upper() for item in PAGINATION_DEFAULTS["power_names"]}
    grounds = {str(item).upper() for item in PAGINATION_DEFAULTS["ground_names"]}
    return upper in powers or upper in grounds


def _net_meta(design: Design) -> dict[str, dict[str, Any]]:
    """net → {rail, klass, direction, port_names, sheets}。同名网跨 sheet 视为同一逻辑网。"""
    meta: dict[str, dict[str, Any]] = {}
    for sheet in design.sheets:
        for net in sheet.nets:
            rail = net.klass in ("power", "ground") or _rail_name(net.name)
            entry = meta.setdefault(str(net.name), {
                "rail": rail, "klass": str(net.klass), "direction": None,
                "port_names": [], "sheets": []})
            entry["klass"] = str(net.klass)
            entry["rail"] = bool(entry["rail"] or rail)
            entry["sheets"].append(str(sheet.id))
    for sheet in design.sheets:
        for port in sheet.ports:
            entry = meta.get(str(port.net))
            if entry is None:
                continue
            if entry["direction"] is None or entry["direction"] == "passive":
                entry["direction"] = str(port.direction)
            if str(port.name) not in entry["port_names"]:
                entry["port_names"].append(str(port.name))
    for name in meta:
        entry = meta[name]
        entry["sheets"] = sorted(set(entry["sheets"]))
        entry["port_names"] = sorted(entry["port_names"])
        if entry["direction"] is None:
            entry["direction"] = "passive"
    return meta


def _side_for(direction: str, given: str | None = None) -> str:
    if given in PORT_SIDES:
        return str(given)
    return {"in": "left", "out": "right", "bidir": "right",
            "power": "top", "passive": "right"}.get(str(direction), "right")


def _link_ports(design: Design, pages: Sequence[PageIR],
                cfg: Mapping[str, Any] | None = None) -> None:
    """补齐/重写页端口：外部端口 + 跨页 + 跨 sheet，同名端口 peers 可追踪。"""
    if not pages:
        return
    include_rails = bool((cfg or {}).get("page_ports_include_rails", False))
    page_index, _order = _page_index(pages)
    net_pages = _net_pin_pages(design, pages)
    meta = _net_meta(design)
    # 收集外部 Port 所在页：端口 net 的第一张有引脚页，否则该 sheet 第一页。
    sheet_pages = _pages_by_sheet(pages)
    external: list[tuple[str, str, Port]] = []   # (sheet, page, port)
    external_anchor: set[tuple[str, str]] = set()   # (page_id, net)
    for sheet in design.sheets:
        pages_of_sheet = sheet_pages.get(str(sheet.id), [])
        if not pages_of_sheet:
            continue
        for port in sorted(sheet.ports, key=lambda item: (str(item.net), str(item.name))):
            candidates = [pid for pid in net_pages.get(str(port.net), [])
                          if page_index[pid].sheet == str(sheet.id)]
            page_id = candidates[0] if candidates else pages_of_sheet[0].id
            external.append((str(sheet.id), page_id, port))
            external_anchor.add((page_id, str(port.net)))

    # 每页要保留的已有端口（place 侧可能已经给了 rail/额外端口）。
    existing: dict[tuple[str, str], list[PagePort]] = {}
    existing_side: dict[tuple[str, str, str], str] = {}
    for page in pages:
        for port in page.ports:
            existing.setdefault((page.id, port.net), []).append(port)
            existing_side.setdefault((page.id, port.net, port.name), port.side)
    desired: dict[tuple[str, str], list[PagePort]] = {}

    def add(page_id: str, port: PagePort) -> None:
        desired.setdefault((page_id, port.net), []).append(port)

    # 1) 跨页连接端：net 出现在 ≥2 页（同 sheet 或跨 sheet）。
    for net_name, page_ids in sorted(net_pages.items()):
        if len(page_ids) < 2:
            continue
        entry = meta.get(net_name, {})
        if entry.get("rail") and not include_rails:
            continue
        direction = str(entry.get("direction") or "bidir")
        names = entry.get("port_names") or [net_name]
        peers = sorted(set(page_ids))
        for position, page_id in enumerate(page_ids):
            page = page_index[page_id]
            if (page_id, net_name) in external_anchor:
                continue      # 该页有外部端口，连接端由外部端口代表
            if position == 0:
                sides = ["right"]
            elif position == len(page_ids) - 1:
                sides = ["left"]
            else:
                sides = ["left", "right"]   # 中间页两端都要出页
            kind = ("inter-sheet" if len(entry.get("sheets") or []) > 1
                    else "interpage")
            for side in sides:
                add(page_id, PagePort(name=names[0], net=net_name,
                                      direction=direction, side=side,
                                      page=page_id, sheet=str(page.sheet),
                                      kind=kind,
                                      peers=[pid for pid in peers
                                             if pid != page_id]))

    # 2) 外部端口：每个 Sheet.port 一个；peers 指向所有其它承载该 net 的页
    #    （跨 sheet 连接因此可从任一端追踪）。
    for sheet_id, page_id, port in external:
        page = page_index[page_id]
        peers = [pid for pid in sorted(set(net_pages.get(str(port.net), [])))
                 if pid != page_id]
        side = _side_for(str(port.direction),
                         port.side or existing_side.get(
                             (page_id, str(port.net), str(port.name))))
        add(page_id, PagePort(name=str(port.name), net=str(port.net),
                              direction=str(port.direction),
                              side=side,
                              page=page_id, sheet=sheet_id, kind="external",
                              peers=peers))

    # 3) 合并：外部端口优先于连接端；place 已给且我们未重算的端口原样保留。
    for page in pages:
        by_net: dict[str, list[PagePort]] = {}
        for key, values in sorted(desired.items()):
            if key[0] != page.id:
                continue
            for port in values:
                by_net.setdefault(port.net, []).append(port)
        page_ports: list[PagePort] = []
        for net in sorted(by_net):
            ports = by_net[net]
            external_ports = [port for port in ports
                              if port.kind == "external"]
            chosen = external_ports or ports
            page_ports.extend(sorted(chosen,
                                     key=lambda port: (port.kind, port.name)))
        seen = {(port.net, port.kind, port.name) for port in page_ports}
        for key, values in sorted(existing.items()):
            if key[0] != page.id:
                continue
            for port in values:
                if by_net.get(port.net):
                    continue          # 该 net 由本次重算负责，避免新旧口径混杂
                if (port.net, port.kind, port.name) in seen:
                    continue
                page_ports.append(port)
                seen.add((port.net, port.kind, port.name))
        page.ports = sorted(page_ports,
                            key=lambda port: (port.net, port.name, port.kind))


def _assign_markers(design: Design, pages: Sequence[PageIR]) -> None:
    """把 Sheet.markers 落到页：Rail 可多页，TP/Probe/NC 恰好一页。"""
    if not pages:
        return
    page_index, _order = _page_index(pages)
    sheet_pages = _pages_by_sheet(pages)
    net_pages = _net_pin_pages(design, pages)
    existing: set[tuple[str, str]] = set()
    for page in pages:
        for marker in page.markers:
            existing.add((page.id, marker.name))
    for sheet in design.sheets:
        pages_of_sheet = sheet_pages.get(str(sheet.id), [])
        if not pages_of_sheet:
            continue
        for marker in sheet.markers:
            placed = [page.id for page in pages
                      if page.sheet == str(sheet.id)
                      and any(item.name == marker.name for item in page.markers)]
            if placed:
                continue
            net_page_ids = [pid for pid in net_pages.get(str(marker.net), [])
                            if page_index[pid].sheet == str(sheet.id)]
            targets: list[str]
            if marker.at is not None:
                hits = [page.id for page in pages_of_sheet
                        if page.rect.contains(_point(marker.at))]
                targets = hits[:1] or net_page_ids[:1] or [pages_of_sheet[0].id]
            elif marker.kind == "Rail" and net_page_ids:
                targets = list(net_page_ids)
            elif net_page_ids:
                targets = [net_page_ids[0]]
            else:
                targets = [pages_of_sheet[0].id]
            for page_id in targets:
                if (page_id, marker.name) in existing:
                    continue
                page_index[page_id].markers.append(marker)
                existing.add((page_id, marker.name))
        for page in pages_of_sheet:
            page.markers = sorted(page.markers,
                                  key=lambda item: (MARKER_KINDS.index(item.kind)
                                                    if item.kind in MARKER_KINDS
                                                    else 99, item.name))


def _point(at: tuple[float, float]):
    from .geometry import Point
    return Point(float(at[0]), float(at[1]))


def _finalize(design: Design, pages: list[PageIR],
              cfg: Mapping[str, Any] | None = None) -> list[PageIR]:
    """补全 components/symbols，算端口链与 marker 归属；返回同一 list。"""
    for page in pages:
        if not page.components and page.poses:
            refs = sorted(page.poses)
            comps: list[Component] = []
            for ref in refs:
                comp = _design_component(design, page.sheet, ref)
                if comp is not None:
                    comps.append(comp)
            page.components = comps
        if not page.symbols and page.components:
            page.symbols = [{"ref": comp.ref, "kind": comp.kind,
                             "pose": _pose_dict(page.poses.get(comp.ref))}
                            for comp in page.components]
    _assign_markers(design, pages)
    _link_ports(design, pages, cfg)
    return pages


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------
def build_pages(design: Design, placement: Any = None, symbols: Any = None,
                styles: Any = None,
                config: Mapping[str, Any] | None = None) -> list[PageIR]:
    """DesignIR → list[PageIR]（有 placement 用 placement，否则独立分页）。"""
    if not isinstance(design, Design):
        raise TypeError("build_pages expects schc.ir.Design, got %r"
                        % (type(design).__name__,))
    style = _as_style(styles) if styles is not None else design.style()
    cfg = normalize_pagination(config)
    if placement is not None:
        return pages_from_placement(design, placement, symbols=symbols,
                                    styles=style, config=cfg)
    pages = paginate(design, symbols=symbols, styles=style, config=cfg)
    return _finalize(design, pages, cfg)


def attach_pages(design: Design, pages: Iterable[PageIR],
                 placement: Any = None, symbols: Any = None,
                 styles: Any = None,
                 config: Mapping[str, Any] | None = None) -> Design:
    """编译并挂到 ``Design.pages``（列表；单页也是长度 1），返回 design。"""
    if not isinstance(design, Design):
        raise TypeError("attach_pages expects schc.ir.Design")
    page_list = list(pages)
    cfg = normalize_pagination(config)
    if placement is not None and not page_list:
        page_list = build_pages(design, placement=placement, symbols=symbols,
                                styles=styles, config=cfg)
    elif not page_list:
        page_list = build_pages(design, symbols=symbols, styles=styles,
                                config=cfg)
    else:
        page_list = _finalize(design, page_list, cfg)
    design.attach_pages(page_list)
    return design


# ---------------------------------------------------------------------------
# 索引与校验
# ---------------------------------------------------------------------------
def port_index(pages: Sequence[PageIR]) -> dict[str, list[PagePort]]:
    """net → 所有页端口（含跨页/跨 sheet 对端），可直接追踪同一逻辑端口。"""
    out: dict[str, list[PagePort]] = {}
    for page in pages:
        for port in page.ports:
            out.setdefault(str(port.net), []).append(port)
    for net in out:
        out[net].sort(key=lambda port: (port.sheet, port.page, port.kind, port.name))
    return out


def marker_index(pages: Sequence[PageIR]) -> dict[str, list[str]]:
    """marker name → 出现它的页 id 列表（Rail 可多页）。"""
    out: dict[str, list[str]] = {}
    for page in pages:
        for marker in page.markers:
            out.setdefault(str(marker.name), []).append(page.id)
    for name in out:
        out[name].sort()
    return out


def page_of_component(pages: Sequence[PageIR]) -> dict[str, str]:
    out: dict[str, str] = {}
    for page in pages:
        for comp in page.components:
            if str(comp.ref) in out:
                raise ValueError("component %r appears on pages %r and %r"
                                 % (comp.ref, out[str(comp.ref)], page.id))
            out[str(comp.ref)] = page.id
    return out


def validate_page_ir(pages: Sequence[PageIR],
                     design: Design | None = None) -> list[str]:
    """页级自洽性 + 与 DesignIR 的对账（不许丢页、丢件、丢端口、丢 marker）。"""
    errors: list[str] = []
    if not isinstance(pages, (list, tuple)):
        return ["pages must be a list (single page is still pages=[one])"]
    if not pages:
        return ["pages is empty"]
    ids: set[str] = set()
    for page in pages:
        if not isinstance(page, PageIR):
            errors.append("page entry is not PageIR: %r" % (type(page).__name__,))
            continue
        if not page.id:
            errors.append("page has empty id")
        if page.id in ids:
            errors.append("duplicate page id %r" % (page.id,))
        ids.add(page.id)
        if not page.sheet:
            errors.append("page %s has empty sheet" % (page.id,))
        if float(page.w) <= 0 or float(page.h) <= 0:
            errors.append("page %s has non-positive size %rx%r"
                          % (page.id, page.w, page.h))
        if float(page.margin) < 0:
            errors.append("page %s has negative margin" % (page.id,))
        if page.frame not in PAGE_FRAMES:
            errors.append("page %s has bad frame %r" % (page.id, page.frame))
        if not (1 <= int(page.number) <= int(page.total) or page.total == 0):
            errors.append("page %s number/total bad: %r/%r"
                          % (page.id, page.number, page.total))
        for ref, pose in sorted(page.poses.items()):
            for axis in ("x", "y"):
                value = float(pose.get(axis, 0.0))
                limit = float(page.w if axis == "x" else page.h)
                if value < -EPS or value > limit + EPS:
                    errors.append("page %s pose %s.%s=%r outside 0..%r"
                                  % (page.id, ref, axis, value, limit))
        if page.components:
            pose_refs = set(page.poses)
            comp_refs = {str(comp.ref) for comp in page.components}
            if pose_refs and pose_refs != comp_refs:
                errors.append("page %s components/poses disagree: %r vs %r"
                              % (page.id, sorted(comp_refs), sorted(pose_refs)))
        for port in page.ports:
            if port.page and port.page != page.id:
                errors.append("page %s port %s claims page %r"
                              % (page.id, port.name, port.page))
            if port.sheet and port.sheet != page.sheet:
                errors.append("page %s port %s claims sheet %r"
                              % (page.id, port.name, port.sheet))
            for peer in port.peers:
                if peer not in ids and len(ids) == len(pages):
                    errors.append("page %s port %s peer %r is not a page"
                                  % (page.id, port.name, peer))
    if not design:
        return errors
    # 与 DesignIR 对账
    design_refs: dict[str, set[str]] = {}
    for sheet in design.sheets:
        design_refs[str(sheet.id)] = {str(comp.ref) for comp in sheet.components}
    seen: dict[str, str] = {}
    page_refs_by_sheet: dict[str, set[str]] = {}
    for page in pages:
        for comp in page.components:
            ref = str(comp.ref)
            if ref in seen and seen[ref] != page.id:
                errors.append("component %s appears on pages %r and %r"
                              % (ref, seen[ref], page.id))
            seen[ref] = page.id
            page_refs_by_sheet.setdefault(str(page.sheet), set()).add(ref)
            if ref not in design_refs.get(str(page.sheet), set()):
                errors.append("page %s has component %s unknown to sheet %s"
                              % (page.id, ref, page.sheet))
    for sheet in design.sheets:
        missing = design_refs[str(sheet.id)] - page_refs_by_sheet.get(str(sheet.id), set())
        if missing:
            errors.append("sheet %s components missing from pages: %r"
                          % (sheet.id, sorted(missing)))
    # 端口可追踪：跨页 net 每页必须有端口。
    net_pages = _net_pin_pages(design, pages)
    meta = _net_meta(design)
    have: dict[str, set[str]] = {}
    for page in pages:
        for port in page.ports:
            have.setdefault(str(port.net), set()).add(page.id)
    for net_name, page_ids in sorted(net_pages.items()):
        if len(page_ids) < 2:
            continue
        if meta.get(net_name, {}).get("rail"):
            continue
        for page_id in page_ids:
            if page_id not in have.get(net_name, set()):
                errors.append("cross-page net %s has no port on page %s"
                              % (net_name, page_id))
    # marker 不丢失：每个设计 marker 至少一页；非 Rail 恰好一页。
    pages_by_sheet = _pages_by_sheet(pages)
    for sheet in design.sheets:
        sheet_page_ids = [page.id for page in pages_by_sheet.get(str(sheet.id), [])]
        for marker in sheet.markers:
            hits = [page.id for page in pages_by_sheet.get(str(sheet.id), [])
                    if any(item.name == marker.name for item in page.markers)]
            if not hits:
                errors.append("sheet %s marker %s (%s) missing from pages %r"
                              % (sheet.id, marker.name, marker.kind, sheet_page_ids))
            elif marker.kind != "Rail" and len(hits) > 1:
                errors.append("sheet %s marker %s placed on multiple pages %r"
                              % (sheet.id, marker.name, hits))
    return errors


__all__ = [
    "PAGINATION_DEFAULTS", "PORT_KINDS", "Frame", "PagePort", "PageIR",
    "normalize_pagination", "resolve_style", "component_frame", "paginate",
    "pages_from_placement", "build_pages", "attach_pages", "build_title_block",
    "port_index", "marker_index", "page_of_component", "validate_page_ir",
]