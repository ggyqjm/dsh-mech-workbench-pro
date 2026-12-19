#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 布线结果自检（route 侧验收）。

独立于布线器内部数据，从 RoutedIR 的 wires/junctions/opens 反推：

* **routability**：每个多引脚 net 的所有引脚是否电气连通；
* **dangling**：导线端点是否都有落点（引脚 / 同网导线 / junction）；
* **body-cross**：导线是否穿过器件本体内部；
* **short**：异网共线重叠或 T 接；
* **junction**：度数 ≥3 的同网点是否都有 junction，且没有多余 junction；
* **orthogonal**：所有线段是否正交。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import EPS, Point, Rect, on_segment, segment_rect_intersects
from .cleanup import junctions_from_wires, segments_from_wires
from .conflicts import classify_orthogonal
from .model import build_sheet_model, normalize_design
from ..port_layout import port_slots as _layout_port_slots

_EPS = 1e-9


class _UnionFind:
    def __init__(self, size: int) -> None:
        self.parent = list(range(size))

    def find(self, value: int) -> int:
        while self.parent[value] != value:
            self.parent[value] = self.parent[self.parent[value]]
            value = self.parent[value]
        return value

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _wire_points(wire: Mapping[str, Any]) -> list[Point]:
    return [Point(float(p[0]), float(p[1])) for p in wire.get("points", [])]


def _segments_of(wires: Sequence[Mapping[str, Any]]) -> list[tuple[int, str, Point, Point]]:
    out: list[tuple[int, str, Point, Point]] = []
    for index, wire in enumerate(wires):
        points = _wire_points(wire)
        for a, b in zip(points, points[1:]):
            out.append((index, str(wire.get("net", "")), a, b))
    return out


def _pin_on_segment(point: Point, a: Point, b: Point) -> bool:
    return on_segment(a, b, point)


def _context_of(item: Mapping[str, Any]) -> str:
    return str(item.get("page") or item.get("sheet") or "")


def _junction_keys(junctions: Sequence[Mapping[str, Any]]
                   ) -> set[tuple[str, float, float]]:
    return {(_context_of(junction), round(float(junction["x"]), 6),
             round(float(junction["y"]), 6)) for junction in junctions}


def _page_field(page: Any, name: str, default: Any = None) -> Any:
    if isinstance(page, Mapping):
        return page.get(name, default)
    return getattr(page, name, default)


def _page_refs(page: Any) -> list[str]:
    if isinstance(page, Mapping):
        raw = page.get("refs")
    else:
        raw = None
        fn = getattr(page, "refs", None)
        if callable(fn):
            try:
                raw = fn()
            except TypeError:
                raw = None
        if raw is None:
            fn = getattr(page, "component_refs", None)
            if callable(fn):
                raw = fn()
    if not raw:
        raw = list(_page_field(page, "poses") or {})
    return [str(ref) for ref in raw]


def _validation_pages(design_obj: ir.Design, routed: Mapping[str, Any]
                      ) -> list[tuple[ir.Sheet, dict[str, Any], str]]:
    """Expand PageIR / multi-page placement into page-local validation sheets."""
    pages = list(routed.get("pages") or [])
    if not pages:
        return [(sheet, dict(routed), str(sheet.id))
                for sheet in design_obj.sheets]
    sheet_by_id = {str(sheet.id): sheet for sheet in design_obj.sheets}
    out: list[tuple[ir.Sheet, dict[str, Any], str]] = []
    for index, page in enumerate(pages):
        page_id = str(_page_field(page, "id") or "p%d" % (index + 1))
        sheet_id = str(_page_field(page, "sheet") or "")
        sheet = sheet_by_id.get(sheet_id)
        if sheet is None:
            sheet = design_obj.sheets[0] if design_obj.sheets else ir.Sheet()
            sheet_id = str(sheet.id)
        refs = set(_page_refs(page))
        components = [component for component in sheet.components
                      if component.ref in refs]
        nets = []
        for net in sheet.nets:
            local_pins = [pin for pin in net.pins
                          if str(pin.component) in refs]
            if not local_pins:
                continue
            nets.append(ir.Net(name=net.name, pins=local_pins,
                               klass=net.klass,
                               constraints=dict(net.constraints)))
        port_objs = []
        for raw_port in (_page_field(page, "ports") or []):
            if not isinstance(raw_port, Mapping):
                continue
            name = str(raw_port.get("name") or "")
            net_name = str(raw_port.get("net") or "")
            if not name or not net_name:
                continue
            direction = str(raw_port.get("direction") or "passive")
            if direction not in ir.DIRECTIONS:
                direction = "passive"
            side = raw_port.get("side")
            if side is not None and str(side) not in ir.PORT_SIDES:
                side = None
            port_objs.append(ir.Port(name=name, net=net_name,
                                     direction=direction,
                                     side=str(side) if side else None))
        page_sheet = ir.Sheet(id=page_id, components=components, nets=nets,
                              ports=port_objs, constraints=[])
        poses = dict(_page_field(page, "poses") or {})
        page_w = float(_page_field(page, "w", 10.0) or 10.0)
        page_h = float(_page_field(page, "h", 14.0) or 14.0)
        page_entry: dict[str, Any] = {"id": page_id, "sheet": sheet_id,
                                      "w": page_w, "h": page_h}
        raw_margin = _page_field(page, "margin", None)
        if raw_margin is not None:
            try:
                page_entry["margin"] = float(raw_margin)
            except (TypeError, ValueError):
                pass
        placement = {"poses": poses,
                     "sheet_sizes": {page_id: {"w": page_w, "h": page_h}},
                     "pages": [page_entry],
                     "cost": dict(routed.get("cost") or {})}
        out.append((page_sheet, placement, page_id))
    return out


def validate_routed(design: ir.Design | Mapping[str, Any], routed: Mapping[str, Any],
                    symbols: Any, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Return a validation report dict for a RoutedIR."""
    design_obj = normalize_design(design)
    errors: list[str] = []
    warnings: list[str] = []
    stats: dict[str, Any] = {
        "nets": 0,
        "routed_nets": 0,
        "wires": 0,
        "wire_length": 0.0,
        "junctions": 0,
        "crossings": 0,
        "dangling": 0,
        "body_hits": 0,
        "opens": 0,
    }
    all_wires = list(routed.get("wires") or [])
    all_junctions = list(routed.get("junctions") or [])
    all_opens = list(routed.get("opens") or [])
    pages = _validation_pages(design_obj, routed)
    multi_sheet = len(pages) > 1 or len(design_obj.sheets) > 1

    total_nets = 0
    routable_nets = 0
    expected_junctions: list[dict[str, Any]] = []
    actual_junctions = _junction_keys(all_junctions)

    for sheet, page_placement, page_id in pages:
        model = build_sheet_model(sheet, page_placement, symbols, margin=1.0)
        port_points_by_net: dict[str, list[Point]] = {}
        for slot in _layout_port_slots(
                model.ports,
                float(getattr(model, "page_width", 0.0) or model.bounds.width),
                float(getattr(model, "page_height", 0.0) or model.bounds.height),
                margin=float(getattr(model, "page_margin", 0.30))):
            port_points_by_net.setdefault(str(slot["net"]), []).append(
                Point(float(slot["x"]), float(slot["y"])))
        sheet_wires = [w for w in all_wires
                       if not multi_sheet or str(w.get("page") or w.get("sheet") or "")
                       == page_id]
        sheet_opens = [o for o in all_opens
                       if not multi_sheet or str(o.get("page") or o.get("sheet") or "")
                       == page_id]
        segment_records = _segments_of(sheet_wires)
        segments_by_net: dict[str, list[tuple[int, Point, Point]]] = {}
        for wire_index, net_name, a, b in segment_records:
            if abs(a.x - b.x) > EPS and abs(a.y - b.y) > EPS:
                errors.append("net %s: non-orthogonal wire segment %r->%r"
                              % (net_name, (a.x, a.y), (b.x, b.y)))
            segments_by_net.setdefault(net_name, []).append((wire_index, a, b))

        stats["nets"] += len(model.nets)
        stats["wires"] += len(sheet_wires)
        stats["opens"] += len(sheet_opens)
        stats["wire_length"] += sum(
            abs(a.x - b.x) + abs(a.y - b.y) for _i, _n, a, b in segment_records)

        for net in model.nets:
            pin_points = [pin.point for pin in net.pins]
            net_segments = segments_by_net.get(net.name, [])
            if len(net.pins) >= 2:
                total_nets += 1
            # -- floating pins ------------------------------------------------
            for pin in net.pins:
                if not any(_pin_on_segment(pin.point, a, b)
                           for _i, a, b in net_segments):
                    if len(net.pins) >= 2:
                        errors.append("floating pin %s on net %s"
                                      % (pin.key, net.name))
            # -- connectivity ---------------------------------------------------
            if len(net.pins) >= 2 and net_segments:
                uf = _UnionFind(len(net_segments))
                for i in range(len(net_segments)):
                    for j in range(i + 1, len(net_segments)):
                        _ii, a, b = net_segments[i]
                        _jj, c, d = net_segments[j]
                        if classify_orthogonal(a, b, c, d) is not None:
                            uf.union(i, j)
                roots: set[int] = set()
                for pin in net.pins:
                    attached = [index for index, (_i, a, b) in enumerate(net_segments)
                                if _pin_on_segment(pin.point, a, b)]
                    if attached:
                        roots.add(uf.find(attached[0]))
                if len(roots) == 1:
                    routable_nets += 1
                elif roots:
                    errors.append("open net %s: %d disconnected pin groups"
                                  % (net.name, len(roots)))
            elif len(net.pins) >= 2:
                errors.append("open net %s: no wires" % net.name)

            # -- dangling wire endpoints ---------------------------------------
            net_wire_indexes = {index for index, a, b in net_segments}
            all_net_segments = [(a, b) for _i, a, b in net_segments]
            for wire_index in net_wire_indexes:
                points = _wire_points(sheet_wires[wire_index])
                if not points:
                    continue
                for endpoint in (points[0], points[-1]):
                    anchored = any(
                        abs(endpoint.x - pin.point.x) < 1e-6
                        and abs(endpoint.y - pin.point.y) < 1e-6
                        for pin in net.pins)
                    if not anchored:
                        anchored = any(
                            abs(endpoint.x - port_point.x) < 1e-6
                            and abs(endpoint.y - port_point.y) < 1e-6
                            for port_point in port_points_by_net.get(net.name,
                                                                     []))
                    if not anchored:
                        for other_index, a, b in net_segments:
                            if other_index == wire_index:
                                continue
                            if _pin_on_segment(endpoint, a, b):
                                anchored = True
                                break
                    if not anchored:
                        stats["dangling"] += 1
                        errors.append("dangling wire endpoint on net %s at (%.3f, %.3f)"
                                      % (net.name, endpoint.x, endpoint.y))

            # -- expected junctions for this net ---------------------------------
            net_wires = [_wire_points(sheet_wires[i])
                         for i in sorted(net_wire_indexes)]
            context = page_id
            for junction in junctions_from_wires(net_wires):
                expected_junctions.append({"x": round(junction.x, 6),
                                           "y": round(junction.y, 6),
                                           "context": context})

        # -- body crossing ------------------------------------------------------
        body_inset = 1e-6
        for component in model.components.values():
            body = component.body_rect
            inner = Rect(body.x0 + body_inset, body.y0 + body_inset,
                         body.x1 - body_inset, body.y1 - body_inset)
            if inner.width <= 0 or inner.height <= 0:
                continue
            for wire_index, net_name, a, b in segment_records:
                if segment_rect_intersects(a, b, inner):
                    stats["body_hits"] += 1
                    errors.append("wire of net %s crosses body of %s"
                                  % (net_name, component.ref))

        # -- shorts / crossings -------------------------------------------------
        for i in range(len(segment_records)):
            _wi, net_a, a, b = segment_records[i]
            for j in range(i + 1, len(segment_records)):
                _wj, net_b, c, d = segment_records[j]
                if net_a == net_b:
                    continue
                relation = classify_orthogonal(a, b, c, d)
                if relation in ("overlap", "touch"):
                    errors.append("short: nets %s and %s touch at segment "
                                  "(%.2f,%.2f)-(%.2f,%.2f) x (%.2f,%.2f)-(%.2f,%.2f)"
                                  % (net_a, net_b, a.x, a.y, b.x, b.y,
                                     c.x, c.y, d.x, d.y))
                elif relation == "cross":
                    stats["crossings"] += 1

    # -- junction set comparison -------------------------------------------------
    expected_unique = {(j["context"], j["x"], j["y"]) for j in expected_junctions}
    missing = expected_unique - actual_junctions
    extra = actual_junctions - expected_unique
    for _context, x, y in sorted(missing):
        errors.append("missing junction at (%.3f, %.3f)" % (x, y))
    for _context, x, y in sorted(extra):
        errors.append("extra junction at (%.3f, %.3f)" % (x, y))
    stats["junctions"] = len(actual_junctions)

    # -- opens -------------------------------------------------------------------
    for opening in all_opens:
        errors.append("open point on net %s at (%.3f, %.3f)"
                      % (opening.get("net"), float(opening.get("x", 0.0)),
                         float(opening.get("y", 0.0))))

    routability = (routable_nets / total_nets) if total_nets else 1.0
    if total_nets and routable_nets != total_nets:
        errors.append("routability %.0f%% (%d/%d nets connected)"
                      % (100.0 * routability, routable_nets, total_nets))
    stats["routed_nets"] = routable_nets
    return {
        "ok": not errors,
        "routability": routability,
        "errors": errors,
        "warnings": warnings,
        "stats": stats,
    }


__all__ = ["validate_routed"]
