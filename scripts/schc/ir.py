#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — DesignIR 数据模型（唯一图结构契约）。

本模块只依赖标准库与 schc.geometry；不得 import 其它 schc 子模块。

v3 增补（对 v2 接口向后兼容：新字段一律有默认值，旧调用方式不变）：

* :class:`Marker` —— 单节点标记（Rail/TP/Probe/NC）。前端必须保留进 IR，
  不得静默丢弃（v3 契约 §2）。
* :class:`PageSpec` —— 单页几何：页尺寸/留白/页框/标题栏；``Sheet.page`` 可显式
  指定固定页，未指定时由 ``pages`` 层按页面容量自动分页。
* :class:`StyleSpec` —— 样式契约（theme/page/grid/字体/线宽/标题栏）。实现为
  Mapping，因此 ``dict(design.styles)`` 等 v2 调用方式仍然成立。
* ``Port.side`` —— 端口方位（left/right/top/bottom），跨页/跨 sheet 端口是
  同一个 Port 对象（v3 契约 §2）。
* ``Sheet.markers`` / ``Sheet.page`` / ``Design.pages``（编译产物槽，永远是
  list，单页也是 ``pages=[one]``）/ ``Design.version=3``。

``validate_design`` 只校验 DesignIR 自身的自洽性；PageIR 的页级校验在
``schc.pages``（不得在本模块 import pages，避免环依赖）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Iterator, Mapping

from .geometry import Point

NET_CLASSES = {"power", "ground", "analog", "digital", "clock",
               "differential", "bus", "nc"}
DIRECTIONS = {"in", "out", "bidir", "passive", "power"}
PORT_SIDES = {"left", "right", "top", "bottom"}
MARKER_KINDS = ("Rail", "TP", "Probe", "NC")
PAGE_FRAMES = {"none", "box", "exam"}
STYLE_THEMES = {"exam", "textbook", "datasheet"}
PAGE_NAMES = {"A4", "A3", "letter", "custom"}

# 标准纸张尺寸（cm，纵向）；StyleSpec.page_cells() 按 cell_cm 折算成格。
PAGE_CM = {"A4": (21.0, 29.7), "A3": (29.7, 42.0), "letter": (21.59, 27.94)}


@dataclass(frozen=True)
class Pose:
    x: float = 0.0
    y: float = 0.0
    rot: int = 0
    mirror: int = 0

    def __post_init__(self) -> None:
        if self.rot not in (0, 90, 180, 270):
            raise ValueError("Pose.rot must be 0/90/180/270, got %r" % (self.rot,))
        if self.mirror not in (0, 1):
            raise ValueError("Pose.mirror must be 0 or 1")

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "rot": self.rot, "mirror": self.mirror}


@dataclass(frozen=True)
class PinRef:
    component: str
    pin: str

    def __str__(self) -> str:
        return "%s.%s" % (self.component, self.pin)

    @classmethod
    def parse(cls, text: str) -> "PinRef":
        if "." not in text:
            raise ValueError("PinRef must look like 'R1.1', got %r" % (text,))
        comp, pin = text.rsplit(".", 1)
        if not comp or not pin:
            raise ValueError("PinRef must look like 'R1.1', got %r" % (text,))
        return cls(comp, pin)


@dataclass
class Component:
    ref: str
    kind: str
    pose: Pose = field(default_factory=Pose)
    params: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ref": self.ref, "kind": self.kind, "pose": self.pose.as_dict(),
                "params": dict(self.params)}


@dataclass
class Net:
    name: str
    pins: list[PinRef] = field(default_factory=list)
    klass: str = "analog"
    constraints: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.klass not in NET_CLASSES:
            raise ValueError("Net.klass %r not in %s" % (self.klass, sorted(NET_CLASSES)))

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "class": self.klass,
                "pins": [str(p) for p in self.pins],
                "constraints": dict(self.constraints)}


@dataclass(frozen=True)
class Marker:
    """单节点标记（Rail/TP/Probe/NC）——v3 契约 §2，前端不得丢弃。

    ``net`` 是它挂靠的网络节点（v1 语义：标记只有一个节点）；``at`` 是可选
    的显式落点（格）；其余网表参数（如 Rail 的上下轨）留在 ``params``。
    """

    name: str
    kind: str
    net: str = ""
    at: tuple[float, float] | None = None
    params: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.name:
            raise ValueError("Marker.name must be non-empty")
        if self.kind not in MARKER_KINDS:
            raise ValueError("Marker.kind %r not in %s"
                             % (self.kind, list(MARKER_KINDS)))
        if self.at is not None:
            if len(self.at) != 2:
                raise ValueError("Marker.at must be [x, y], got %r" % (self.at,))
            object.__setattr__(self, "at",
                               (float(self.at[0]), float(self.at[1])))

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "kind": self.kind, "net": self.net}
        if self.at is not None:
            out["at"] = [self.at[0], self.at[1]]
        if self.params:
            out["params"] = dict(self.params)
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Marker":
        at = data.get("at")
        return cls(name=str(data.get("name", "")),
                   kind=str(data.get("kind", "")),
                   net=str(data.get("net", "")),
                   at=(tuple(at) if at is not None else None),
                   params=dict(data.get("params") or {}))


@dataclass(frozen=True)
class PageSpec:
    """单页几何（v3 契约 §3）；坐标单位是格，pose 相对页左下角。"""

    id: str = ""
    sheet: str = ""
    w: float = 10.0
    h: float = 14.0
    margin: float = 0.5
    frame: str = "box"
    title_block: dict[str, Any] = field(default_factory=dict)
    unit: str = "cell"

    def __post_init__(self) -> None:
        if float(self.w) <= 0 or float(self.h) <= 0:
            raise ValueError("PageSpec w/h must be > 0, got %r/%r"
                             % (self.w, self.h))
        if float(self.margin) < 0:
            raise ValueError("PageSpec.margin must be >= 0, got %r" % (self.margin,))
        if self.frame not in PAGE_FRAMES:
            raise ValueError("PageSpec.frame %r not in %s"
                             % (self.frame, sorted(PAGE_FRAMES)))
        if str(self.unit) != "cell":
            raise ValueError("PageSpec.unit must be 'cell', got %r" % (self.unit,))

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "sheet": self.sheet, "w": self.w, "h": self.h,
                "margin": self.margin, "frame": self.frame,
                "title_block": dict(self.title_block), "unit": self.unit}

    @classmethod
    def from_mapping(cls, data: Any, sheet: str = "", page_id: str = "",
                     cell_cm: float = 1.0) -> "PageSpec | None":
        if data is None:
            return None
        if isinstance(data, PageSpec):
            return data
        if not isinstance(data, Mapping):
            raise ValueError("PageSpec must be a mapping, got %r" % (type(data).__name__,))
        raw = dict(data)
        if "w" in raw and "h" in raw:
            w, h = float(raw["w"]), float(raw["h"])
        elif "w_cm" in raw and "h_cm" in raw:
            w, h = float(raw["w_cm"]) / cell_cm, float(raw["h_cm"]) / cell_cm
        else:
            w, h = 10.0, 14.0
        return cls(id=str(raw.get("id") or page_id or ""),
                   sheet=str(raw.get("sheet") or sheet),
                   w=w, h=h,
                   margin=float(raw.get("margin", 0.5)),
                   frame=str(raw.get("frame", "box")),
                   title_block=dict(raw.get("title_block") or {}),
                   unit=str(raw.get("unit", "cell")))


@dataclass
class StyleSpec(Mapping[str, Any]):
    """v3 样式契约（v3 契约 §3）。

    实现为 ``Mapping[str, Any]``：``dict(design.styles)``、``styles["font_family"]``、
    ``json.dump(styles.as_dict())`` 三种 v2 用法都成立。未知键（size_cm、clock、
    active_low…）原样收进 ``extra`` 并出现在 ``as_dict()`` 里，不丢信息。
    """

    theme: str = "textbook"
    page: str = "custom"
    grid: float = 0.5
    font_family: str = "serif"
    font_size_pt: float = 10.0
    wire_width_pt: float = 0.8
    symbol_width_pt: float = 0.8
    title_block: dict[str, Any] = field(default_factory=dict)
    cell_cm: float = 1.0
    page_size: dict[str, float] = field(default_factory=lambda: {"w": 10.0, "h": 14.0})
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.theme not in STYLE_THEMES:
            raise ValueError("StyleSpec.theme %r not in %s"
                             % (self.theme, sorted(STYLE_THEMES)))
        if self.page not in PAGE_NAMES:
            raise ValueError("StyleSpec.page %r not in %s"
                             % (self.page, sorted(PAGE_NAMES)))
        if float(self.grid) < 0:
            raise ValueError("StyleSpec.grid must be >= 0, got %r" % (self.grid,))
        if float(self.font_size_pt) <= 0:
            raise ValueError("StyleSpec.font_size_pt must be > 0")
        for name in ("wire_width_pt", "symbol_width_pt"):
            if float(getattr(self, name)) <= 0:
                raise ValueError("StyleSpec.%s must be > 0" % (name,))
        if float(self.cell_cm) <= 0:
            raise ValueError("StyleSpec.cell_cm must be > 0")
        if (float(self.page_size.get("w", 0)) <= 0
                or float(self.page_size.get("h", 0)) <= 0):
            raise ValueError("StyleSpec.page_size must have positive w/h, got %r"
                             % (self.page_size,))

    # -- Mapping protocol -------------------------------------------------
    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "theme": self.theme, "page": self.page, "grid": self.grid,
            "font_family": self.font_family, "font_size_pt": self.font_size_pt,
            "wire_width_pt": self.wire_width_pt,
            "symbol_width_pt": self.symbol_width_pt,
            "title_block": dict(self.title_block), "cell_cm": self.cell_cm,
            "page_size": dict(self.page_size),
        }
        for key, value in self.extra.items():
            out.setdefault(str(key), value)
        return out

    def __getitem__(self, key: str) -> Any:
        try:
            return self.as_dict()[key]
        except KeyError:
            raise KeyError(key)

    def __iter__(self) -> Iterator[str]:
        return iter(self.as_dict())

    def __len__(self) -> int:
        return len(self.as_dict())

    # -- helpers ----------------------------------------------------------
    def merged(self, overrides: Mapping[str, Any] | None = None) -> "StyleSpec":
        if not overrides:
            return self
        merged = self.as_dict()
        merged.update(dict(overrides))
        return StyleSpec.from_mapping(merged)

    def page_cells(self) -> tuple[float, float]:
        """页面容量（格）：命名纸张按 cell_cm 折算，custom 用 page_size。"""
        if self.page in PAGE_CM:
            w_cm, h_cm = PAGE_CM[self.page]
            orientation = str(self.extra.get("orientation") or "portrait").lower()
            if orientation.startswith("land"):
                w_cm, h_cm = h_cm, w_cm
            return (round(w_cm / self.cell_cm, 4), round(h_cm / self.cell_cm, 4))
        return (float(self.page_size["w"]), float(self.page_size["h"]))

    @classmethod
    def from_mapping(cls, data: Any = None) -> "StyleSpec":
        if isinstance(data, StyleSpec):
            merged = data.as_dict()
            merged.update(dict(data.extra))
            return StyleSpec.from_mapping(merged)
        if data is None:
            return cls()
        if not isinstance(data, Mapping):
            raise ValueError("StyleSpec must be a mapping, got %r"
                             % (type(data).__name__,))
        raw = dict(data)
        consumed: set[str] = set()

        def take(*names: str) -> Any:
            for name in names:
                if name in raw:
                    consumed.add(name)
                    return raw[name]
            return None

        theme = take("theme")
        page = take("page")
        page_size: dict[str, float] | None = None
        if isinstance(page, Mapping):
            page_size = {"w": float(page.get("w", 10.0)),
                         "h": float(page.get("h", 14.0))}
            page = str(page.get("name") or "custom")
        elif page is not None:
            page = str(page)
        grid = take("grid")
        font_family = take("font_family", "family")
        font_size_pt = take("font_size_pt", "label_pt")
        wire_width_pt = take("wire_width_pt", "wire_width")
        symbol_width_pt = take("symbol_width_pt", "symbol_width")
        title_block = take("title_block")
        cell_cm = take("cell_cm")
        raw_page_size = take("page_size")
        if isinstance(raw_page_size, Mapping):
            page_size = {"w": float(raw_page_size.get("w", 10.0)),
                         "h": float(raw_page_size.get("h", 14.0))}
        extra: dict[str, Any] = {}
        for key, value in raw.items():
            if key not in consumed:
                extra[str(key)] = value
        spec = cls(
            theme=str(theme) if theme is not None else "textbook",
            page=str(page) if page is not None else "custom",
            grid=float(grid) if grid is not None else 0.5,
            font_family=str(font_family) if font_family is not None else "serif",
            font_size_pt=float(font_size_pt) if font_size_pt is not None else 10.0,
            wire_width_pt=float(wire_width_pt) if wire_width_pt is not None else 0.8,
            symbol_width_pt=(float(symbol_width_pt)
                             if symbol_width_pt is not None else 0.8),
            title_block=dict(title_block or {}),
            cell_cm=float(cell_cm) if cell_cm is not None else 1.0,
            page_size=page_size or {"w": 10.0, "h": 14.0},
            extra=extra,
        )
        return spec


@dataclass
class Port:
    name: str
    net: str
    direction: str = "passive"
    side: str | None = None

    def __post_init__(self) -> None:
        if self.direction not in DIRECTIONS:
            raise ValueError("Port.direction %r not in %s" % (self.direction, sorted(DIRECTIONS)))
        if self.side is not None and self.side not in PORT_SIDES:
            raise ValueError("Port.side %r not in %s" % (self.side, sorted(PORT_SIDES)))

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "direction": self.direction,
                               "net": self.net}
        if self.side is not None:
            out["side"] = self.side
        return out


@dataclass
class Sheet:
    id: str = "main"
    components: list[Component] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    ports: list[Port] = field(default_factory=list)
    constraints: list[dict[str, Any]] = field(default_factory=list)
    markers: list[Marker] = field(default_factory=list)
    page: PageSpec | None = None

    def component(self, ref: str) -> Component:
        for c in self.components:
            if c.ref == ref:
                return c
        raise KeyError("component %r not found" % (ref,))

    def net(self, name: str) -> Net:
        for n in self.nets:
            if n.name == name:
                return n
        raise KeyError("net %r not found" % (name,))

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id,
                               "components": [c.as_dict() for c in self.components],
                               "nets": [n.as_dict() for n in self.nets],
                               "ports": [p.as_dict() for p in self.ports],
                               "constraints": list(self.constraints)}
        # 只在用到 v3 能力时补键：旧设计（无 marker/固定页）JSON 形状不变。
        if self.markers:
            out["markers"] = [m.as_dict() for m in self.markers]
        if self.page is not None:
            out["page"] = self.page.as_dict()
        return out


def _page_as_dict(value: Any) -> Any:
    if value is None:
        return None
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        return as_dict()
    return dict(value) if isinstance(value, Mapping) else value


@dataclass
class Design:
    sheets: list[Sheet] = field(default_factory=lambda: [Sheet()])
    styles: dict[str, Any] = field(default_factory=dict)
    version: int = 3
    # 编译产物槽：pages.build_pages()/place.solve_pages() 的 PageIR 列表。
    # 永远是 list（单页是 pages=[one]）；输入侧 DesignIR 不要求填。
    pages: list[Any] = field(default_factory=list)

    def sheet(self, sheet_id: str | None = None) -> Sheet:
        if sheet_id is None:
            return self.sheets[0]
        for s in self.sheets:
            if s.id == sheet_id:
                return s
        raise KeyError("sheet %r not found" % (sheet_id,))

    def style(self) -> StyleSpec:
        return StyleSpec.from_mapping(self.styles)

    def attach_pages(self, pages: Iterable[Any]) -> "Design":
        """挂上编译出的 PageIR 列表（原地，返回 self 便于链式调用）。"""
        self.pages = list(pages)
        return self

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"version": self.version,
                               "sheets": [s.as_dict() for s in self.sheets],
                               "styles": dict(self.styles)}
        if self.pages:
            out["pages"] = [_page_as_dict(page) for page in self.pages]
        return out


def validate_design(design: Design, symbol_kinds: Iterable[str] | None = None) -> list[str]:
    """Return a list of human-readable violations; empty means valid."""
    errors: list[str] = []
    known = set(symbol_kinds) if symbol_kinds is not None else None
    for sheet in design.sheets:
        refs: set[str] = set()
        pin_owner: dict[str, str] = {}
        for c in sheet.components:
            if c.ref in refs:
                errors.append("sheet %s: duplicate component ref %s" % (sheet.id, c.ref))
            refs.add(c.ref)
            if known is not None and c.kind not in known:
                errors.append("sheet %s: unknown symbol kind %s (%s)"
                              % (sheet.id, c.kind, c.ref))
        net_names = {str(net.name) for net in sheet.nets}
        for net in sheet.nets:
            for pin in net.pins:
                key = str(pin)
                if key in pin_owner and net.klass != "nc":
                    errors.append("sheet %s: pin %s on two nets (%s, %s)"
                                  % (sheet.id, key, pin_owner[key], net.name))
                pin_owner[key] = net.name
                if pin.component not in refs:
                    errors.append("sheet %s: net %s references missing component %s"
                                  % (sheet.id, net.name, pin.component))
        for port in sheet.ports:
            if port.net not in net_names:
                errors.append("sheet %s: port %s references missing net %s"
                              % (sheet.id, port.name, port.net))
            if port.side is not None and port.side not in PORT_SIDES:
                errors.append("sheet %s: port %s has bad side %r"
                              % (sheet.id, port.name, port.side))
        marker_names: set[str] = set()
        for marker in sheet.markers:
            if marker.name in marker_names:
                errors.append("sheet %s: duplicate marker name %s"
                              % (sheet.id, marker.name))
            marker_names.add(marker.name)
            if marker.kind not in MARKER_KINDS:
                errors.append("sheet %s: marker %s has bad kind %r"
                              % (sheet.id, marker.name, marker.kind))
            if marker.net and marker.net not in net_names:
                errors.append("sheet %s: marker %s references missing net %s"
                              % (sheet.id, marker.name, marker.net))
        if sheet.page is not None:
            if sheet.page.sheet and sheet.page.sheet != sheet.id:
                errors.append("sheet %s: PageSpec.sheet is %r"
                              % (sheet.id, sheet.page.sheet))
    return errors


def iter_pins(design: Design) -> Iterable[tuple[str, PinRef]]:
    for sheet in design.sheets:
        for net in sheet.nets:
            for pin in net.pins:
                yield sheet.id, pin


def iter_markers(design: Design) -> Iterable[tuple[str, Marker]]:
    for sheet in design.sheets:
        for marker in sheet.markers:
            yield sheet.id, marker


__all__ = ["NET_CLASSES", "DIRECTIONS", "PORT_SIDES", "MARKER_KINDS",
           "PAGE_FRAMES", "STYLE_THEMES", "PAGE_NAMES", "PAGE_CM",
           "Pose", "PinRef", "Component", "Net", "Port", "Marker", "PageSpec",
           "StyleSpec", "Sheet", "Design", "validate_design", "iter_pins",
           "iter_markers"]