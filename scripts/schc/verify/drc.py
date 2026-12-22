#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Design rule check (DRC) for a placed / routed schematic v2 IR.

Checks geometry only — electrical intent is ERC's job.  The checks mirror the
"进卷面会扣分" hard errors of the v1 exam gate (tools/exam_score.py D1/D2/D6)
plus the routing invariants of the frozen RoutedIR contract:

    DRC-001  component body overlap / clearance
    DRC-002  component outside the sheet
    DRC-003  wire crosses a component body
    DRC-004  dangling wire endpoint
    DRC-005  pin not connected to a wire of its net
    DRC-006  different nets touch / overlap (short)
    DRC-007  wire touches a foreign pin
    DRC-008  junction without at least three same-net branches
    DRC-009  branch point without a junction dot
    DRC-010  free wire vertex off the 0.5-cell grid
    DRC-011  open / unrouted net (routing failure)
    DRC-012  wire outside the sheet
    DRC-013  zero-length segment
    DRC-014  non-orthogonal segment

Coordinates are cells (contract §1).  All predicates come from
:mod:`schc.geometry` — no second geometry implementation lives here.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import (EPS, Point, Rect, point_segment_distance,
                        rects_overlap, segment_rect_intersects)
from . import model

DRC_RULES = (
    "DRC-001", "DRC-002", "DRC-003", "DRC-004", "DRC-005", "DRC-006",
    "DRC-007", "DRC-008", "DRC-009", "DRC-010", "DRC-011", "DRC-012",
    "DRC-013", "DRC-014",
)

DEFAULTS: dict[str, float] = {
    "body_clearance": 0.02,    # cells between component bodies
    "pin_tol": 0.06,           # wire-to-pin contact tolerance
    "endpoint_tol": 0.03,      # endpoint-on-segment tolerance
    "junction_tol": 0.04,
    "grid": 0.5,
    "grid_tol": 0.02,
}


@dataclass(frozen=True)
class Segment:
    net: str
    a: Point
    b: Point
    wire: int
    index: int

    @property
    def length(self) -> float:
        return self.a.distance_to(self.b)


def _cfg(config: Mapping[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULTS)
    if config:
        for key in DEFAULTS:
            if key in config and config[key] is not None:
                out[key] = float(config[key])
    return out


def _placed_design(design: ir.Design, poses: Mapping[str, Any]) -> ir.Design:
    """Return a copy of *design* with component poses overridden by Placement."""
    sheets: list[ir.Sheet] = []
    for sheet in design.sheets:
        comps = []
        for comp in sheet.components:
            pose = poses.get(comp.ref, comp.pose)
            pd = model.pose_dict(pose)
            comps.append(ir.Component(
                ref=comp.ref, kind=comp.kind,
                pose=ir.Pose(x=pd["x"], y=pd["y"], rot=pd["rot"],
                             mirror=pd["mirror"]),
                params=dict(comp.params)))
        sheets.append(ir.Sheet(id=sheet.id, components=comps, nets=sheet.nets,
                               ports=sheet.ports, constraints=sheet.constraints))
    return ir.Design(sheets=sheets, styles=design.styles, version=design.version)


def _wires(routed: Mapping[str, Any]) -> list[dict[str, Any]]:
    raw = routed.get("wires") or []
    if not isinstance(raw, list):
        raise model.VerifyError("routed.wires must be a list")
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, Mapping):
            raise model.VerifyError("routed.wires[%d] is not an object" % idx)
        net = str(item.get("net") or "")
        points = item.get("points") or []
        pts: list[Point] = []
        if not isinstance(points, (list, tuple)):
            raise model.VerifyError("routed.wires[%d].points must be a list" % idx)
        for p in points:
            if not isinstance(p, (list, tuple)) or len(p) < 2:
                raise model.VerifyError("routed.wires[%d].points has bad point %r"
                                        % (idx, p))
            pts.append(Point(float(p[0]), float(p[1])))
        out.append({"net": net, "points": pts, "sheet": item.get("sheet"),
                    "page": item.get("page"), "index": idx})
    return out


def segments_of(wires: Sequence[Mapping[str, Any]]) -> list[Segment]:
    out: list[Segment] = []
    for wire in wires:
        pts: list[Point] = list(wire["points"])
        for i in range(len(pts) - 1):
            out.append(Segment(str(wire["net"]), pts[i], pts[i + 1],
                               int(wire["index"]), i))
    return out


def _is_orthogonal(seg: Segment, tol: float = 1e-6) -> bool:
    return abs(seg.a.x - seg.b.x) <= tol or abs(seg.a.y - seg.b.y) <= tol


def _proper_crossing(s1: Segment, s2: Segment) -> bool:
    """True only for a proper interior crossing (not touching/collinear)."""
    a, b, c, d = s1.a, s1.b, s2.a, s2.b
    rx, ry = b.x - a.x, b.y - a.y
    sx, sy = d.x - c.x, d.y - c.y
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return False
    t = ((c.x - a.x) * sy - (c.y - a.y) * sx) / den
    u = ((c.x - a.x) * ry - (c.y - a.y) * rx) / den
    return 1e-9 < t < 1 - 1e-9 and 1e-9 < u < 1 - 1e-9


def _collinear_overlap(s1: Segment, s2: Segment, tol: float = 1e-6) -> bool:
    # both horizontal or both vertical
    if abs(s1.a.y - s1.b.y) <= tol and abs(s2.a.y - s2.b.y) <= tol:
        if abs(s1.a.y - s2.a.y) > tol:
            return False
        lo1, hi1 = sorted((s1.a.x, s1.b.x))
        lo2, hi2 = sorted((s2.a.x, s2.b.x))
        return min(hi1, hi2) - max(lo1, lo2) > tol
    if abs(s1.a.x - s1.b.x) <= tol and abs(s2.a.x - s2.b.x) <= tol:
        if abs(s1.a.x - s2.a.x) > tol:
            return False
        lo1, hi1 = sorted((s1.a.y, s1.b.y))
        lo2, hi2 = sorted((s2.a.y, s2.b.y))
        return min(hi1, hi2) - max(lo1, lo2) > tol
    return False


def _point_on(seg: Segment, p: Point, tol: float) -> bool:
    return point_segment_distance(p, seg.a, seg.b) <= tol


def _endpoint_hits_segment(p: Point, seg: Segment, tol: float) -> bool:
    return _point_on(seg, p, tol)


def count_crossings(segments: Sequence[Segment]) -> int:
    """Number of proper crossings between wires of different nets."""
    count = 0
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            s1, s2 = segments[i], segments[j]
            if s1.net == s2.net:
                continue
            if _proper_crossing(s1, s2):
                count += 1
    return count


def wire_length(segments: Sequence[Segment]) -> float:
    return round(sum(s.length for s in segments), 6)


def _pin_positions(geoms: Mapping[str, model.ComponentGeom],
                   design: ir.Design) -> dict[str, tuple[Point, str]]:
    """``'R1.1' -> (absolute point, net name)`` for every placed pin."""
    out: dict[str, tuple[Point, str]] = {}
    for sheet in design.sheets:
        for net in sheet.nets:
            for pin in net.pins:
                geom = geoms.get(pin.component)
                if geom is None or pin.pin not in geom.pins:
                    continue
                out["%s.%s" % (pin.component, pin.pin)] = (
                    geom.pins[pin.pin], net.name)
    return out


def _page_groups(design: ir.Design, place: Mapping[str, Any],
                 route: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Resolve placement pages to ``(id, refs, w, h, sheet)`` groups.

    ``place.solve`` may emit several pages ("main:p1", …), each with its own
    local coordinate origin and size.  Component-overlap checks must run
    *within* one page; comparing coordinates across pages would be meaningless.
    """
    pages = list(route.get("pages") or place.get("pages") or [])
    groups: list[dict[str, Any]] = []
    if pages:
        for item in pages:
            if not isinstance(item, Mapping):
                continue
            raw = (item.get("w"), item.get("h"))
            try:
                w, h = float(raw[0]), float(raw[1])
            except (TypeError, ValueError):
                w = h = 0.0
            try:
                margin = float(item.get("margin", 0.3) or 0.3)
            except (TypeError, ValueError):
                margin = 0.3
            groups.append({"id": str(item.get("id") or "main"),
                           "refs": set(str(r) for r in item.get("refs") or []),
                           "w": w, "h": h, "margin": margin,
                           "bands": dict(item.get("bands") or {}),
                           "sheet": str(item.get("sheet") or "main")})
        if groups:
            return groups
    # No page metadata: one group with every component and the sole sheet size.
    sheet = design.sheets[0] if design.sheets else ir.Sheet()
    size = model.sheet_size({"sheet_sizes": dict(route.get("sheet_sizes")
                                                 or place.get("sheet_sizes") or {})},
                            sheet.id)
    bands_all = dict(route.get("bands") or place.get("bands") or {})
    groups.append({"id": sheet.id, "refs": None, "sheet": sheet.id,
                   "bands": dict(bands_all.get(sheet.id) or {}), "margin": 0.3,
                   "w": size[0] if size else 0.0,
                   "h": size[1] if size else 0.0})
    return groups


def run(design: ir.Design | Mapping[str, Any], routed: Any = None,
        placement: Any = None, symbols: Any = None,
        config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run DRC on a RoutedIR (or placement-only IR).

    ``routed`` carries ``poses``/``sheet_sizes`` per the contract; when only a
    placement is supplied the wire checks are skipped and a placement-only DRC
    is produced (status ``"partial"``).
    """
    d = model.as_design(design)
    reg = model.as_symbols(symbols)
    route = model.routed_dict(routed)
    place = model.placement_dict(placement)
    if not route and place:
        route = dict(place)
    poses = dict(place.get("poses") or {})
    poses.update(dict(route.get("poses") or {}))
    sizes = dict(place.get("sheet_sizes") or {})
    sizes.update(dict(route.get("sheet_sizes") or {}))
    cfg = _cfg(config)
    placed = _placed_design(d, poses) if poses else d
    all_geoms = model.component_geometry(placed, reg)
    groups = _page_groups(placed, place, route)
    findings: list[dict[str, Any]] = []
    stats: dict[str, Any] = {
        "components": len(all_geoms),
        "symbols_resolved": sum(1 for g in all_geoms.values()
                                if g.body_rect is not None),
        "pages": len(groups),
        "wires": 0, "segments": 0, "junctions": 0, "crossings": 0,
        "wire_length": 0.0,
        "pin_checks": bool(reg) and all(g.kind in reg for g in all_geoms.values()),
    }

    # ---- component overlap / clearance + page bounds (per placement page) ----
    for group in groups:
        if group["refs"] is None:
            geom_list = list(all_geoms.values())
        else:
            geom_list = [all_geoms[ref] for ref in sorted(group["refs"])
                         if ref in all_geoms]
        if reg:
            for i in range(len(geom_list)):
                for j in range(i + 1, len(geom_list)):
                    a, b = geom_list[i], geom_list[j]
                    ra = a.body_rect or a.bbox_rect
                    rb = b.body_rect or b.bbox_rect
                    if rects_overlap(ra, rb, margin=cfg["body_clearance"]):
                        findings.append(model.violation(
                            "DRC-001", "error",
                            "%s and %s overlap (body clearance %.3g cells)"
                            % (a.ref, b.ref, cfg["body_clearance"]),
                            sheet=group["sheet"], refs=[a.ref, b.ref],
                            data={"a": a.ref, "b": b.ref, "page": group["id"]}))
        if group["w"] > 0 and group["h"] > 0 and reg:
            w, h = group["w"], group["h"]
            page_rect = Rect(0.0, 0.0, w, h)
            for geom in geom_list:
                if not page_rect.contains(Point(geom.bbox_rect.x0, geom.bbox_rect.y0)) \
                        or not page_rect.contains(
                            Point(geom.bbox_rect.x1, geom.bbox_rect.y1)):
                    findings.append(model.violation(
                        "DRC-002", "error",
                        "%s lies outside the %.2fx%.2f cell sheet"
                        % (geom.ref, w, h), sheet=group["sheet"], refs=[geom.ref],
                        location=geom.bbox_rect.center.as_tuple(),
                        data={"page": group["id"]}))

    # ---- wires (page-aware) ---------------------------------------------
    # v3 multi-page RoutedIR carries a page id on every wire/junction/open.
    # Each page is checked in its own coordinate space; comparing wires/nets
    # across pages produced phantom DRC-004/005/006/011 on G17/G19.
    has_routing = bool(route.get("wires") is not None or route.get("opens")
                       or 'wires' in route)
    raw_wires = _wires(route) if has_routing else []
    stats["wire_scope"] = str(groups[0]["id"])
    stats["pages_scope"] = [str(group["id"]) for group in groups]
    stats["unpaged_wires"] = []
    stats["wires"] = 0
    stats["segments"] = 0
    stats["junctions"] = 0
    stats["crossings"] = 0
    stats["wire_length"] = 0.0
    port_nets = frozenset(str(p.net) for s in d.sheets for p in s.ports)

    def _page_items(key: str, group: Mapping[str, Any], multi: bool
                    ) -> list[dict[str, Any]]:
        """route[key] items belonging to *group* (page-less items = first page)."""
        rows: list[dict[str, Any]] = []
        for item in route.get(key) or []:
            if not isinstance(item, Mapping):
                continue
            raw_page = item.get("page")
            if multi:
                if raw_page and str(raw_page) != str(group["id"]):
                    continue
                if not raw_page and group is not groups[0]:
                    continue
            rows.append(dict(item))
        return rows

    for group in groups:
        page_id = str(group["id"])
        multi = len(groups) > 1
        if multi:
            page_wires = [w for w in raw_wires
                          if str(w.get("page") or "") == page_id]
            if group is groups[0]:
                # Legacy page-less wires belong to the first page only; copying
                # them into every page recreates cross-page phantom shorts.
                for wire in raw_wires:
                    if not wire.get("page"):
                        page_wires.append(wire)
                        stats["unpaged_wires"].append(int(wire["index"]))
        else:
            page_wires = list(raw_wires)
        if group["refs"] is None:
            page_geoms = dict(all_geoms)
        else:
            page_geoms = {ref: all_geoms[ref] for ref in sorted(group["refs"])
                          if ref in all_geoms}
        segments = segments_of(page_wires)
        page = ((group["w"], group["h"])
                if group["w"] > 0 and group["h"] > 0 else None)
        page_margin = float(group.get("margin", 0.3) or 0.3)
        page_bands = dict(group.get("bands") or {})
        sheet_page = next((s for s in placed.sheets if s.id == group["sheet"]),
                          placed.sheets[0] if placed.sheets else ir.Sheet())
        page_open_items = _page_items("opens", group, multi)
        page_junction_items = _page_items("junctions", group, multi)
        junctions: list[Point] = []
        for item in page_junction_items:
            try:
                junctions.append(Point(float(item.get("x", 0.0)),
                                       float(item.get("y", 0.0))))
            except (TypeError, ValueError):
                continue
        stats["wires"] += len(page_wires)
        stats["segments"] += len(segments)
        stats["junctions"] += len(junctions)
        stats["wire_length"] = round(
            stats["wire_length"] + wire_length(segments), 6)
        page_route = dict(route)
        page_route["opens"] = page_open_items
        # Exact port anchor points for this page (including auto-created
        # inter-page ports that are absent from ``design.sheets.ports``).
        port_points: list[Point] = []
        route_page = next((item for item in (route.get("pages") or [])
                           if isinstance(item, Mapping)
                           and str(item.get("id") or "") == page_id), None)
        if route_page is not None:
            try:
                from ..port_layout import port_slots as _port_slots
                for slot in _port_slots(route_page.get("ports") or [],
                                        float(route_page.get("w") or 0.0),
                                        float(route_page.get("h") or 0.0),
                                        page_margin):
                    port_points.append(Point(float(slot["x"]), float(slot["y"])))
            except Exception:
                port_points = []
        # Local ground glyphs at DC supply sources are legal wire terminals.
        for _lg in ((route_page.get("local_grounds") if route_page else None)
                    or route.get("local_grounds") or []):
            if not isinstance(_lg, Mapping):
                continue
            if route_page is not None and str(_lg.get("page") or "") not in ("", str(route_page.get("id") or "")):
                continue
            try:
                port_points.append(Point(float(_lg.get("x", 0.0)), float(_lg.get("y", 0.0))))
            except (TypeError, ValueError):
                pass
        page_refs = set(page_geoms)
        page_nets = [net for net in sheet_page.nets
                     if any(pin.component in page_refs for pin in net.pins)]
        pin_pos = _pin_positions(page_geoms, placed)
        pin_net = {key: net for key, (_point, net) in pin_pos.items()}
        pin_point = {key: point for key, (point, _net) in pin_pos.items()}

        if not has_routing:
            continue
        stats["crossings"] += count_crossings(segments)

        # per segment checks
        for seg in segments:
            if seg.length <= EPS:
                findings.append(model.violation(
                    "DRC-013", "warning", "zero-length wire segment on net %r"
                    % seg.net, nets=[seg.net], location=seg.a.as_tuple()))
                continue
            if not _is_orthogonal(seg):
                findings.append(model.violation(
                    "DRC-014", "warning",
                    "non-orthogonal wire segment on net %r (%.2f,%.2f)->(%.2f,%.2f)"
                    % (seg.net, seg.a.x, seg.a.y, seg.b.x, seg.b.y),
                    nets=[seg.net], location=seg.a.as_tuple()))
            if page is not None:
                w, h = page
                for p in (seg.a, seg.b):
                    if not (-1e-9 <= p.x <= w + 1e-9 and -1e-9 <= p.y <= h + 1e-9):
                        findings.append(model.violation(
                            "DRC-012", "error",
                            "wire on net %r leaves the %.2fx%.2f cell sheet"
                            % (seg.net, w, h), nets=[seg.net], location=p.as_tuple()))
                        break
            for geom in page_geoms.values():
                body = geom.body_rect
                if body is None:
                    continue
                shrink = min(0.01, max(0.0, min(body.width, body.height) * 0.05))
                probe = body.expand(-shrink) if shrink else body
                if probe.width <= 0 or probe.height <= 0:
                    continue
                if segment_rect_intersects(seg.a, seg.b, probe):
                    findings.append(model.violation(
                        "DRC-003", "error",
                        "wire on net %r crosses the body of %s"
                        % (seg.net, geom.ref), nets=[seg.net], refs=[geom.ref],
                        location=body.center.as_tuple()))
            # foreign pin contact
            if stats["pin_checks"]:
                for key, point in pin_point.items():
                    if point_segment_distance(point, seg.a, seg.b) <= cfg["pin_tol"]:
                        if pin_net.get(key) != seg.net:
                            findings.append(model.violation(
                                "DRC-007", "error",
                                "wire on net %r touches foreign pin %s (net %r)"
                                % (seg.net, key, pin_net.get(key)),
                                nets=[seg.net], refs=[key],
                                location=point.as_tuple()))

        # different-net shorts (collinear overlap / touching endpoints)
        for i in range(len(segments)):
            for j in range(i + 1, len(segments)):
                s1, s2 = segments[i], segments[j]
                if s1.net == s2.net:
                    continue
                short = False
                if _collinear_overlap(s1, s2):
                    short = True
                else:
                    for p, other in ((s1.a, s2), (s1.b, s2),
                                     (s2.a, s1), (s2.b, s1)):
                        if _endpoint_hits_segment(p, other, cfg["endpoint_tol"]):
                            # only a true touch counts; a proper crossing is legal
                            if not _proper_crossing(s1, s2):
                                short = True
                                break
                if short:
                    findings.append(model.violation(
                        "DRC-006", "error",
                        "different nets %r and %r touch/overlap — electrical short"
                        % (s1.net, s2.net), nets=[s1.net, s2.net]))

        # junction handling (page-local)
        for point in junctions:
            nets_touching = {s.net for s in segments
                             if _point_on(s, point, cfg["junction_tol"])}
            if len(nets_touching) > 1:
                findings.append(model.violation(
                    "DRC-006", "error",
                    "junction at (%.2f, %.2f) merges different nets %s"
                    % (point.x, point.y, ", ".join(sorted(nets_touching))),
                    nets=sorted(nets_touching), location=point.as_tuple()))
            same = [s for s in segments if s.net in nets_touching
                    and _point_on(s, point, cfg["junction_tol"])]
            branches = _branch_count(same, point, cfg["junction_tol"])
            if branches < 3:
                findings.append(model.violation(
                    "DRC-008", "warning",
                    "junction at (%.2f, %.2f) joins only %d branch(es)"
                    % (point.x, point.y, branches), location=point.as_tuple()))
        # missing junction at 3+ same-net branch points
        branch_points = _branch_points(segments, junctions, cfg["junction_tol"])
        for point, net in branch_points:
            findings.append(model.violation(
                "DRC-009", "warning",
                "net %r has a %d-way branch at (%.2f, %.2f) without a junction dot"
                % (net, _branch_count([s for s in segments if s.net == net], point,
                                      cfg["junction_tol"]), point.x, point.y),
                nets=[net], location=point.as_tuple()))

        # off-grid free vertices (D6 of the v1 exam gate)
        grid = float(cfg["grid"])
        grid_x0 = float(page_bands.get("left", 0.0))
        grid_y0 = float(page_bands.get("bottom", 0.0))
        seen_off: set[tuple[float, float]] = set()
        pin_points = list(pin_point.values())
        if stats["pin_checks"]:
            for seg in segments:
                for point in (seg.a, seg.b):
                    key = (round(point.x, 4), round(point.y, 4))
                    if key in seen_off:
                        continue
                    if any(point.distance_to(q) <= cfg["pin_tol"] for q in pin_points):
                        continue
                    if any(point.distance_to(j) <= cfg["junction_tol"] for j in junctions):
                        continue
                    gx = (point.x - grid_x0) / grid
                    gy = (point.y - grid_y0) / grid
                    if abs(gx - round(gx)) <= cfg["grid_tol"] and \
                            abs(gy - round(gy)) <= cfg["grid_tol"]:
                        continue
                    seen_off.add(key)
                    findings.append(model.violation(
                        "DRC-010", "warning",
                        "free wire vertex (%.3f, %.3f) is off the %.3g-cell grid"
                        % (point.x, point.y, grid), location=point.as_tuple()))

        # dangling endpoints (requires a resolved pin map; otherwise an
        # endpoint that lands on an unknown pin would be a false positive)
        if stats["pin_checks"]:
            for seg in segments:
                for point in (seg.a, seg.b):
                    if _endpoint_connected(seg, point, segments, pin_pos, pin_net,
                                           junctions, page_route, cfg,
                                           port_nets=port_nets, page=page,
                                           margin=page_margin,
                                           port_points=port_points):
                        continue
                    findings.append(model.violation(
                        "DRC-004", "error",
                        "dangling wire endpoint on net %r at (%.2f, %.2f)"
                        % (seg.net, point.x, point.y), nets=[seg.net],
                        location=point.as_tuple()))

        # pin connectivity (page-local pins and page-local wires)
        if stats["pin_checks"]:
            for key, (point, net) in pin_pos.items():
                if not _net_has_wire(net, page_wires):
                    continue
                if any(s.net == net and point_segment_distance(point, s.a, s.b)
                       <= cfg["pin_tol"] for s in segments):
                    continue
                findings.append(model.violation(
                    "DRC-005", "error",
                    "pin %s (net %r) is not touched by any wire of its net"
                    % (key, net), nets=[net], refs=[key],
                    location=point.as_tuple()))

        # unrouted nets / explicit opens (only nets with pins on this page)
        open_nets = {str(item.get("net")) for item in page_open_items}
        for net in page_nets:
            if net.klass == "nc" or len(net.pins) < 2:
                continue
            if net.name in open_nets:
                continue  # reported once per explicit open below
            if not _net_has_wire(net.name, page_wires):
                findings.append(model.violation(
                    "DRC-011", "error",
                    "net %r has %d pins but no wire (unrouted)"
                    % (net.name, len(net.pins)), nets=[net.name]))
        for item in page_open_items:
            findings.append(model.violation(
                "DRC-011", "error",
                "router left net %r open at (%s, %s)"
                % (item.get("net"), item.get("x"), item.get("y")),
                nets=[str(item.get("net"))],
                location=[float(item.get("x", 0.0)), float(item.get("y", 0.0))]))

    if not has_routing:
        stats["pin_checks"] = False

    findings.sort(key=model.finding_sort_key)
    errors, warnings = model.split_findings(findings)
    status = "fail" if errors else "pass"
    if not has_routing:
        status = "partial"
    return {"errors": errors, "warnings": warnings, "checked": stats,
            "rules": list(DRC_RULES), "status": status}


def _net_has_wire(net: str, wires: Sequence[Mapping[str, Any]]) -> bool:
    return any(str(w["net"]) == net and len(w["points"]) >= 2 for w in wires)


def _branch_count(segments: Sequence[Segment], point: Point, tol: float) -> int:
    """Number of distinct wire directions leaving *point*.

    A segment whose interior passes through *point* contributes two directions
    (the wire continues on both sides); a segment ending at the point
    contributes one.
    """
    dirs: set[tuple[int, int]] = set()

    def _add(dx: float, dy: float) -> None:
        if abs(dx) <= tol and abs(dy) <= tol:
            return
        if abs(dx) >= abs(dy):
            dirs.add((1 if dx > 0 else -1, 0))
        else:
            dirs.add((0, 1 if dy > 0 else -1))

    for seg in segments:
        if not _point_on(seg, point, tol):
            continue
        da = point.distance_to(seg.a)
        db = point.distance_to(seg.b)
        if da > tol and db > tol:
            _add(seg.a.x - point.x, seg.a.y - point.y)
            _add(seg.b.x - point.x, seg.b.y - point.y)
        else:
            other = seg.b if da <= db else seg.a
            _add(other.x - point.x, other.y - point.y)
    return len(dirs)


def _branch_points(segments: Sequence[Segment], junctions: Sequence[Point],
                   tol: float) -> list[tuple[Point, str]]:
    """Same-net points where 3+ distinct directions meet and no junction exists."""
    candidates: dict[tuple[int, int], str] = {}
    for seg in segments:
        for p in (seg.a, seg.b):
            candidates[(round(p.x / tol), round(p.y / tol))] = seg.net
    out: list[tuple[Point, str]] = []
    for (rx, ry), net in candidates.items():
        point = Point(rx * tol, ry * tol)
        if any(point.distance_to(j) <= tol for j in junctions):
            continue
        same = [s for s in segments if s.net == net and _point_on(s, point, tol)]
        if _branch_count(same, point, tol) >= 3:
            out.append((point, net))
    return out


def _endpoint_connected(seg: Segment, point: Point, segments: Sequence[Segment],
                        pin_pos: Mapping[str, tuple[Point, str]],
                        pin_net: Mapping[str, str], junctions: Sequence[Point],
                        route: Mapping[str, Any], cfg: Mapping[str, Any],
                        port_nets: frozenset[str] = frozenset(),
                        page: tuple[float, float] | None = None,
                        margin: float = 0.3,
                        port_points: Sequence[Point] = ()) -> bool:
    # pin of the same net
    for key, (pin_point, net) in pin_pos.items():
        if net == seg.net and point.distance_to(pin_point) <= cfg["pin_tol"]:
            return True
    # junction
    if any(point.distance_to(j) <= cfg["junction_tol"] for j in junctions):
        return True
    # another same-net segment
    for other in segments:
        if other is seg or other.net != seg.net:
            continue
        if _point_on(other, point, cfg["endpoint_tol"]):
            return True
    # Exact page port anchor (external or auto inter-page port)
    for pp in port_points:
        if point.distance_to(pp) <= max(float(cfg.get("pin_tol", 0.06)), 0.06):
            return True
    # page port terminal: the router ends a port net exactly on the page edge
    # (the arrow glyph is drawn there).  Without this, every Port<>gate net
    # would be reported as a dangling endpoint although it is a legal terminal.
    if seg.net in port_nets and page is not None:
        w, h = page
        tol = max(float(cfg.get("pin_tol", 0.06)), 0.06)
        on_edge = (abs(point.x - margin) <= tol
                   or abs(point.x - (w - margin)) <= tol
                   or abs(point.y - margin) <= tol
                   or abs(point.y - (h - margin)) <= tol)
        if on_edge and -tol <= point.x <= w + tol and -tol <= point.y <= h + tol:
            return True
    # explicit open marker
    for item in route.get("opens") or []:
        if isinstance(item, Mapping) and str(item.get("net")) == seg.net:
            try:
                op = Point(float(item.get("x", 0.0)), float(item.get("y", 0.0)))
            except (TypeError, ValueError):
                continue
            if point.distance_to(op) <= cfg["junction_tol"]:
                return True
    return False


__all__ = ["DRC_RULES", "DEFAULTS", "Segment", "segments_of", "count_crossings",
           "wire_length", "run"]
