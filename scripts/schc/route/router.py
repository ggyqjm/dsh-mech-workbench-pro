#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 正交布线器主流程。

``route.solve(design, placement, symbols, config) -> RoutedIR``

流程：几何建模 → 引脚逃离点 → Hanan/可见性图 → 逐网 Steiner 布线 →
失败网 rip-up & reroute → 清理（去死端/合并/junction）→ RoutedIR。
"""
from __future__ import annotations

import copy
import math
from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import EPS, Point, Rect, bbox_of_points, polyline_length
from .bundle import BundleRegistry, detect_bundles
from .cleanup import CleanResult, cleanup_net, segments_from_wires
from .conflicts import RouteStore, classify_orthogonal
from .config import RouteConfig
from .hanan import HananGrid
from .model import (
    NetSpec, SheetModel, SymbolRegistry, build_sheet_model, normalize_design,
)
from .steiner import NetRouteResult, Terminal, route_net

_CLASS_RANK = {
    "power": 0,
    "ground": 1,
    "clock": 2,
    "differential": 3,
    "bus": 4,
    "analog": 5,
    "digital": 6,
    "nc": 9,
}


class Router:
    """Stateful orthogonal router for one design."""

    def __init__(self, design: ir.Design | Mapping[str, Any], placement: Any,
                 symbols: Any, config: RouteConfig | Mapping[str, Any] | None = None) -> None:
        self.design = normalize_design(design)
        self.placement = placement
        self.config = RouteConfig.from_mapping(config)
        self.symbols = SymbolRegistry(symbols)

    # -- public ------------------------------------------------------------
    def solve(self) -> dict[str, Any]:
        placement_dict = self._placement_dict()
        routed: dict[str, Any] = copy.deepcopy(placement_dict)
        pages = list(placement_dict.get("pages") or [])
        if len(pages) > 1 and len(self.design.sheets) == 1:
            wires, junctions, opens, total_length, total_crossings = \
                self._route_pages(pages, placement_dict)
        else:
            sheets = [s for s in self.design.sheets
                      if self.config.sheet_id is None or s.id == self.config.sheet_id]
            if not sheets:
                raise KeyError("sheet %r not found" % (self.config.sheet_id,))
            wires, junctions, opens, total_length, total_crossings = \
                self._route_sheets(sheets, placement_dict)

        # Deduplicate junction points (different nets may share a point in weird specs).
        unique: dict[tuple[str, float, float], dict[str, Any]] = {}
        for junction in junctions:
            key = (str(junction.get("page") or junction.get("sheet") or ""),
                   round(junction["x"], 6), round(junction["y"], 6))
            unique[key] = junction
        routed["wires"] = wires
        routed["junctions"] = [unique[key] for key in sorted(unique)]
        routed["opens"] = opens
        cost = dict(routed.get("cost") or {})
        cost["wirelength"] = round(total_length, 6)
        cost["crossings"] = int(total_crossings)
        routed["cost"] = cost
        return routed

    def _route_sheets(self, sheets: Sequence[ir.Sheet],
                      placement_dict: Mapping[str, Any]
                      ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                 list[dict[str, Any]], float, int]:
        all_wires: list[dict[str, Any]] = []
        all_junctions: list[dict[str, Any]] = []
        all_opens: list[dict[str, Any]] = []
        total_length = 0.0
        total_crossings = 0
        multi_sheet = len(sheets) > 1 or len(self.design.sheets) > 1
        for sheet in sheets:
            model = build_sheet_model(sheet, placement_dict, self.symbols,
                                      margin=self.config.margin)
            wires, junctions, opens = self._route_sheet(model)
            if multi_sheet:
                for wire in wires:
                    wire["sheet"] = sheet.id
                for junction in junctions:
                    junction["sheet"] = sheet.id
                for opening in opens:
                    opening["sheet"] = sheet.id
            all_wires.extend(wires)
            all_junctions.extend(junctions)
            all_opens.extend(opens)
            total_length += sum(polyline_length([Point(p[0], p[1]) for p in w["points"]])
                                for w in wires)
            total_crossings += _count_crossings(wires)
        return all_wires, all_junctions, all_opens, total_length, total_crossings

    def _route_pages(self, pages: Sequence[Mapping[str, Any]],
                     placement_dict: Mapping[str, Any]
                     ) -> tuple[list[dict[str, Any]], list[dict[str, Any]],
                                list[dict[str, Any]], float, int]:
        """Route a single-sheet design that the placer split into multiple pages.

        Each page is an independent coordinate space; wires/junctions/opens are
        tagged with ``page``. Nets whose pins span pages cannot be connected and
        are reported as open points on their respective pages.
        """
        sheet = self.design.sheets[0]
        poses = placement_dict.get("poses") or {}
        page_of: dict[str, str] = {}
        page_refs: dict[str, set[str]] = {}
        for page in pages:
            page_id = str(page.get("id"))
            refs = {str(ref) for ref in page.get("refs") or []}
            page_refs[page_id] = refs
            for ref in refs:
                page_of[ref] = page_id
        full_model = build_sheet_model(sheet, placement_dict, self.symbols,
                                       margin=self.config.margin)
        all_wires: list[dict[str, Any]] = []
        all_junctions: list[dict[str, Any]] = []
        all_opens: list[dict[str, Any]] = []
        total_length = 0.0
        total_crossings = 0
        for page in pages:
            page_id = str(page.get("id"))
            refs = page_refs[page_id]
            components = [component for component in sheet.components
                          if component.ref in refs]
            nets = [net for net in sheet.nets
                    if net.pins and all(pin.component in refs for pin in net.pins)]
            ports = [port for port in sheet.ports
                     if any(net.name == port.net for net in nets)]
            page_sheet = ir.Sheet(id=page_id, components=components, nets=nets,
                                  ports=ports)
            page_placement = {
                "poses": {ref: poses[ref] for ref in refs if ref in poses},
                "sheet_sizes": {page_id: {"w": float(page.get("w", 10.0)),
                                          "h": float(page.get("h", 14.0))}},
                "cost": dict(placement_dict.get("cost") or {}),
            }
            model = build_sheet_model(page_sheet, page_placement, self.symbols,
                                      margin=self.config.margin)
            wires, junctions, opens = self._route_sheet(model)
            for wire in wires:
                wire["page"] = page_id
            for junction in junctions:
                junction["page"] = page_id
            for opening in opens:
                opening["page"] = page_id
            all_wires.extend(wires)
            all_junctions.extend(junctions)
            all_opens.extend(opens)
            total_length += sum(polyline_length([Point(p[0], p[1]) for p in w["points"]])
                                for w in wires)
            total_crossings += _count_crossings(wires)
        # Cross-page nets: report every pin as an open point on its own page.
        for net in sheet.nets:
            if any(all(pin.component in refs for pin in net.pins)
                   for refs in page_refs.values()):
                continue
            for pin_ref in net.pins:
                pin = full_model.pins.get(str(pin_ref))
                if pin is None:
                    continue
                all_opens.append({"net": net.name,
                                  "x": round(pin.point.x, 6),
                                  "y": round(pin.point.y, 6),
                                  "page": page_of.get(pin_ref.component, "")})
        return all_wires, all_junctions, all_opens, total_length, total_crossings

    # -- internals ----------------------------------------------------------
    def _placement_dict(self) -> dict[str, Any]:
        if isinstance(self.placement, Mapping):
            return dict(self.placement)
        if hasattr(self.placement, "as_dict"):
            return dict(self.placement.as_dict())
        raise TypeError("placement must be a mapping, got %r" % type(self.placement))

    def _route_sheet(self, model: SheetModel) -> tuple[
            list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        config = self.config
        obstacles = [rect.expand(config.body_margin) for rect in model.bodies]
        obstacle_by_ref = {ref: obstacles[index]
                           for index, ref in enumerate(model.components)}

        terminals_by_net: dict[str, list[Terminal]] = {}
        all_escape_points: list[Point] = []
        chosen_escapes: list[tuple[str, Point]] = []
        pin_points_by_net = {net.name: [pin.point for pin in net.pins]
                             for net in model.nets}
        for net in model.nets:
            terminals: list[Terminal] = []
            routable = len(net.pins) > 1 and net.klass != "nc"
            if routable:
                reserved: list[Point] = []
                for name, points in pin_points_by_net.items():
                    if name != net.name:
                        reserved.extend(points)
                reserved.extend(point for name, point in chosen_escapes
                                if name != net.name)
                for pin in net.pins:
                    escape_point, stub = self._escape_point(pin, model, obstacles,
                                                            obstacle_by_ref, reserved)
                    terminals.append(Terminal(pin_point=pin.point,
                                              route_point=escape_point, stub=stub))
                    all_escape_points.append(escape_point)
                    chosen_escapes.append((net.name, escape_point))
            terminals_by_net[net.name] = terminals

        grid = self._build_grid(model, all_escape_points, obstacles)
        store = RouteStore()
        for net in model.nets:
            terminals = terminals_by_net.get(net.name, [])
            # Reserve pin points and escape points: no other net may route
            # through a terminal it cannot legally connect to.  Stubs are
            # merged into the store when the net is actually routed, so an
            # unrouted net's future stubs do not wall off corridors early.
            store.set_pin_points(net.name,
                                 [pin.point for pin in net.pins]
                                 + [terminal.route_point for terminal in terminals])

        bundles = BundleRegistry(detect_bundles(model.nets, config))
        ordered = self._order_nets(model.nets, bundles)

        routed: dict[str, CleanResult] = {}
        opens: list[dict[str, Any]] = []
        pending: list[NetSpec] = list(ordered)
        given_up: set[str] = set()
        ripups = 0
        rounds = 0

        while pending and rounds < config.max_rounds:
            rounds += 1
            net = pending.pop(0)
            name = net.name
            if name in routed or name in given_up:
                continue
            terminals = terminals_by_net.get(name, [])
            if len(terminals) <= 1:
                routed[name] = CleanResult(wires=[], junctions=[], segment_count=0)
                continue
            result = route_net(net, terminals, grid, store, config, bundles)
            terminal_points = [terminal.pin_point for terminal in terminals]
            partial = cleanup_net(result.segments, terminal_points) if result.segments else None
            if result.ok:
                if partial is None:
                    partial = CleanResult(wires=[], junctions=[], segment_count=0)
                routed[name] = partial
                store.add_net(name, segments_from_wires(partial.wires))
                continue
            # Failure: try rip-up & reroute when blockers exist.
            if result.failed_pins and ripups < config.max_ripup:
                blockers = self._find_blockers(result, terminals, grid, store)
                if blockers:
                    victim = self._choose_victim(blockers, model, routed)
                    if victim is not None:
                        victim_clean = routed.pop(victim)
                        store.remove_net(victim)
                        # Re-queued victim is rerouted after the failed net.
                        pending.insert(0, _net_by_name(model.nets, victim))
                        pending.insert(0, net)
                        ripups += 1
                        del victim_clean
                        continue
            if partial is not None and partial.wires:
                routed[name] = partial
                store.add_net(name, segments_from_wires(partial.wires))
            for pin_point in result.failed_pins:
                opens.append({"net": name, "x": round(pin_point.x, 6),
                              "y": round(pin_point.y, 6)})
            given_up.add(name)

        # Assemble output.
        wires: list[dict[str, Any]] = []
        junctions: list[dict[str, float]] = []
        for net in model.nets:
            clean = routed.get(net.name)
            if clean is None:
                continue
            for polyline in clean.wires:
                if len(polyline) < 2:
                    continue
                wires.append({"net": net.name,
                              "points": [[round(p.x, 6), round(p.y, 6)]
                                         for p in polyline]})
            for junction in clean.junctions:
                junctions.append({"x": round(junction.x, 6),
                                  "y": round(junction.y, 6)})
        wires.sort(key=lambda item: (item["net"], item["points"]))
        opens.sort(key=lambda item: (item["net"], item["y"], item["x"]))
        return wires, junctions, opens

    # -- escape points ------------------------------------------------------
    def _escape_point(self, pin: Any, model: SheetModel,
                      obstacles: Sequence[Rect],
                      obstacle_by_ref: Mapping[str, Rect],
                      reserved: Sequence[Point] = ()) -> tuple[Point,
                                                               tuple[tuple[Point, Point], ...] | None]:
        """Find a free point just outside the owning symbol.

        Normally the escape is a straight stub along the pin normal.  In dense
        placements neighbouring pins crowd the same gap, so a second candidate
        family bends sideways after leaving the pin (L-shaped stub).
        """
        config = self.config
        component = model.components.get(pin.ref)
        own_body: Rect | None = component.body_rect if component is not None else None
        own_obstacle = obstacle_by_ref.get(pin.ref)
        min_separation = max(config.grid * 0.4, 0.15)
        direction = pin.direction
        perpendicular = Point(-direction.y, direction.x)

        required = 0.0
        if own_body is not None and _rect_contains_point(own_body, pin.point):
            if direction.x > 0:
                required = own_body.x1 - pin.point.x + config.body_margin
            elif direction.x < 0:
                required = pin.point.x - own_body.x0 + config.body_margin
            elif direction.y > 0:
                required = own_body.y1 - pin.point.y + config.body_margin
            elif direction.y < 0:
                required = pin.point.y - own_body.y0 + config.body_margin
        base = max(config.escape, required + config.grid * 0.5)
        distances = [base, base + config.grid, base + 2 * config.grid,
                     0.25, 0.4, 0.6, base + 4 * config.grid]
        offsets = [0.0, config.grid, -config.grid, 2 * config.grid,
                   -2 * config.grid]
        candidates: list[tuple[float, float]] = [(distance, 0.0)
                                                 for distance in distances]
        for distance in distances[:4]:
            for offset in offsets[1:]:
                candidates.append((distance, offset))
        for distance, offset in candidates:
            bend = Point(pin.point.x + direction.x * distance,
                         pin.point.y + direction.y * distance)
            escape = Point(bend.x + perpendicular.x * offset,
                           bend.y + perpendicular.y * offset)
            if not _inside_bounds(escape, model.bounds):
                continue
            if not _inside_bounds(bend, model.bounds):
                continue
            if _point_blocked(escape, obstacles, own_obstacle):
                continue
            if _point_blocked(bend, obstacles, own_obstacle):
                continue
            if any(escape.distance_to(point) < min_separation - EPS
                   for point in reserved):
                continue
            stub_points = [pin.point, bend]
            if abs(offset) > EPS:
                stub_points.append(escape)
            stub = tuple((stub_points[i], stub_points[i + 1])
                         for i in range(len(stub_points) - 1))
            if _stub_polyline_hits_obstacle(stub_points, obstacles, own_obstacle):
                continue
            return escape, stub
        # Last resort: pin itself (only valid when it already sits on open grid).
        return pin.point, None

    # -- grid ---------------------------------------------------------------
    def _build_grid(self, model: SheetModel, escape_points: Sequence[Point],
                    obstacles: Sequence[Rect]) -> HananGrid:
        config = self.config
        xs: list[float] = []
        ys: list[float] = []
        bounds = model.bounds
        # Uniform grid (capped resolution for very large sheets).
        def uniform(lo: float, hi: float) -> list[float]:
            width = max(hi - lo, config.grid)
            count = int(math.floor(width / config.grid))
            step = config.grid if count <= 400 else width / 400.0
            return [lo + index * step for index in range(int(math.floor(width / step)) + 1)]
        xs.extend(uniform(bounds.x0, bounds.x1))
        ys.extend(uniform(bounds.y0, bounds.y1))
        xs.extend([bounds.x0, bounds.x1])
        ys.extend([bounds.y0, bounds.y1])
        # All pins (so wires can terminate exactly) and escape points.
        for component in model.components.values():
            for pin in component.pins:
                xs.append(pin.point.x)
                ys.append(pin.point.y)
        for point in escape_points:
            xs.append(point.x)
            ys.append(point.y)
        # Obstacle boundaries (actual and expanded) guarantee routing channels.
        # Clamp helper-written coordinates to the page: an obstacle flush with
        # the sheet edge must not create routing columns outside the sheet.
        def within_x(value: float) -> float:
            return min(max(value, bounds.x0), bounds.x1)

        def within_y(value: float) -> float:
            return min(max(value, bounds.y0), bounds.y1)

        for rect in obstacles:
            xs.extend([within_x(rect.x0), within_x(rect.x1),
                       within_x(rect.x0 - config.grid),
                       within_x(rect.x1 + config.grid)])
            ys.extend([within_y(rect.y0), within_y(rect.y1),
                       within_y(rect.y0 - config.grid),
                       within_y(rect.y1 + config.grid)])
        return HananGrid(xs, ys, obstacles)

    # -- ordering / rip-up --------------------------------------------------
    def _order_nets(self, nets: Sequence[NetSpec], bundles: BundleRegistry) -> list[NetSpec]:
        config = self.config

        def bbox_area(net: NetSpec) -> float:
            if not net.pins:
                return 0.0
            rect = bbox_of_points([pin.point for pin in net.pins])
            return rect.width * rect.height

        def key(net: NetSpec) -> tuple[Any, ...]:
            priority = -float(net.constraints.get("priority", 0.0) or 0.0)
            bundle_rank = bundles.sort_key(net.name)
            class_rank = _CLASS_RANK.get(net.klass, 7)
            return (priority, bundle_rank, class_rank, -len(net.pins),
                    bbox_area(net), net.name)

        if config.net_order:
            explicit = {name: index for index, name in enumerate(config.net_order)}
            return sorted(nets, key=lambda net: (explicit.get(net.name, 10_000), key(net)))
        return sorted(nets, key=key)

    def _find_blockers(self, result: NetRouteResult, terminals: Sequence[Terminal],
                       grid: HananGrid, store: RouteStore) -> list[str]:
        if not result.failed_pins:
            return []
        bbox = bbox_of_points(list(result.failed_pins)).expand(self.config.grid * 4.0)
        return sorted(store.nets_near(bbox))

    def _choose_victim(self, blockers: Sequence[str], model: SheetModel,
                       routed: Mapping[str, CleanResult]) -> str | None:
        candidates: list[tuple[float, str]] = []
        for name in blockers:
            clean = routed.get(name)
            if clean is None:
                continue
            net = _net_by_name(model.nets, name, required=False)
            if net is None:
                continue
            if net.klass in ("power", "ground", "clock"):
                continue
            length = sum(polyline_length(polyline) for polyline in clean.wires)
            candidates.append((-length, name))
        if not candidates:
            # All blockers are critical: rip the longest anyway as a last resort.
            for name in blockers:
                clean = routed.get(name)
                if clean is not None:
                    candidates.append((-sum(polyline_length(p) for p in clean.wires),
                                       name))
        if not candidates:
            return None
        candidates.sort()
        return candidates[0][1]


def _net_by_name(nets: Sequence[NetSpec], name: str,
                 required: bool = True) -> NetSpec | None:
    for net in nets:
        if net.name == name:
            return net
    if required:
        raise KeyError("net %r not found" % (name,))
    return None


def _rect_contains_point(rect: Rect, point: Point) -> bool:
    return (rect.x0 - EPS <= point.x <= rect.x1 + EPS
            and rect.y0 - EPS <= point.y <= rect.y1 + EPS)


def _inside_bounds(point: Point, bounds: Rect) -> bool:
    return (bounds.x0 - EPS <= point.x <= bounds.x1 + EPS
            and bounds.y0 - EPS <= point.y <= bounds.y1 + EPS)


def _point_blocked(point: Point, obstacles: Sequence[Rect],
                   allow_rect: Rect | None) -> bool:
    for rect in obstacles:
        if allow_rect is not None and rect is allow_rect:
            continue
        if (rect.x0 + EPS < point.x < rect.x1 - EPS
                and rect.y0 + EPS < point.y < rect.y1 - EPS):
            return True
    return False


def _stub_polyline_hits_obstacle(points: Sequence[Point], obstacles: Sequence[Rect],
                                 allow_rect: Rect | None) -> bool:
    from ..geometry import segment_rect_intersects
    inner_obstacles = []
    for rect in obstacles:
        if allow_rect is not None and rect is allow_rect:
            continue
        inner = Rect(rect.x0 + EPS, rect.y0 + EPS, rect.x1 - EPS, rect.y1 - EPS)
        if inner.width > 0 and inner.height > 0:
            inner_obstacles.append(inner)
    for start, end in zip(points, points[1:]):
        if any(segment_rect_intersects(start, end, rect) for rect in inner_obstacles):
            return True
    return False


def _count_crossings(wires: Sequence[Mapping[str, Any]]) -> int:
    segments: list[tuple[str, Point, Point]] = []
    for wire in wires:
        points = [Point(float(p[0]), float(p[1])) for p in wire["points"]]
        for a, b in zip(points, points[1:]):
            segments.append((str(wire["net"]), a, b))
    count = 0
    for i in range(len(segments)):
        net_a, a, b = segments[i]
        for j in range(i + 1, len(segments)):
            net_b, c, d = segments[j]
            if net_a == net_b:
                continue
            if classify_orthogonal(a, b, c, d) == "cross":
                count += 1
    return count


def solve(design: ir.Design | Mapping[str, Any], placement: Any, symbols: Any,
          config: RouteConfig | Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Route a placed design and return a RoutedIR dict."""
    return Router(design, placement, symbols, config).solve()


__all__ = ["Router", "solve"]
