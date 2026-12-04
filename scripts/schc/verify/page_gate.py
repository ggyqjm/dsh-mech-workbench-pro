#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Page-aware DRC / ERC (v3 contract §3 / §6 ``page_ir_gate``).

v2's DRC/ERC ran on one flat coordinate space: a multi-page placement was
checked by grouping components, but wires, pins and labels were compared as if
every page shared one origin.  This module checks the real page contract:

    bbox    每个元件的墨迹必须落在它所在页的页框内；导线不得越页
    pages   页 id 唯一、页尺寸/边距有效、页码/标题栏可读
    labels  标注/结点/开点必须能归属到某一页（多页时不许悬空）
    cross   跨页网络必须有端口/网标作为跨页连接；端口网不能在某页缺席

Rule ids are in their own ``PDRC-*`` / ``PERC-*`` namespace so they can be
added to reports without renumbering the frozen v2 DRC/ERC rules.  The gate is
independent of place/route/label/render: it consumes the frozen IRs and the
:mod:`schc.verify.pages` normal form only.
"""
from __future__ import annotations

from typing import Any, Mapping

from .. import ir
from ..geometry import Point, Rect, point_segment_distance, rects_overlap, \
    segment_rect_intersects
from . import model, pages

PAGE_DRC_RULES = (
    "PDRC-001",  # component ink leaves its page
    "PDRC-002",  # two component bodies overlap on the same page
    "PDRC-003",  # wire leaves its page
    "PDRC-004",  # wire has no page (multi-page)
    "PDRC-005",  # wire crosses a body on its own page
    "PDRC-006",  # wire touches a foreign pin on its own page
    "PDRC-007",  # component missing an unambiguous page
    "PDRC-008",  # duplicate page id
    "PDRC-009",  # invalid page size / margin
    "PDRC-010",  # label / junction / open cannot be attributed to a page
)

PAGE_ERC_RULES = (
    "PERC-001",  # cross-page net without port / net label connector
    "PERC-002",  # port net does not appear on the page that carries the port
    "PERC-003",  # port is not attached to a page in a multi-page design
    "PERC-004",  # page number / title block incomplete
    "PERC-005",  # canonical PageIR reconciliation (lost page/part/port/marker)
)

RULES = PAGE_DRC_RULES + PAGE_ERC_RULES

DEFAULTS: dict[str, float] = {
    "body_clearance": 0.02,
    "pin_tol": 0.06,
    "page_tol": 1e-6,
    "min_page": 1.0,
    "label_margin": 0.0,
}


def _cfg(config: Mapping[str, Any] | None) -> dict[str, float]:
    out = dict(DEFAULTS)
    if config:
        for key in DEFAULTS:
            if config.get(key) is not None:
                try:
                    out[key] = float(config[key])
                except (TypeError, ValueError):
                    pass
    return out


def _finding(rule: str, severity: str, message: str, *, page: pages.PageView | None,
             refs: list[str] | None = None, nets: list[str] | None = None,
             location: tuple[float, float] | None = None,
             data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    payload = {"page": page.id} if page is not None else None
    if data:
        payload = {**(payload or {}), **dict(data)}
    return model.violation(rule, severity, message,
                           sheet=page.sheet if page is not None else None,
                           refs=refs, nets=nets, location=location, data=payload)


def _components_by_ref(design: ir.Design) -> dict[str, ir.Component]:
    return {comp.ref: comp for sheet in design.sheets for comp in sheet.components}


def _page_geoms(design: ir.Design, page: pages.PageView,
                symbols: Mapping[str, Any],
                poses: Mapping[str, Any]) -> dict[str, model.ComponentGeom]:
    sheet = next((s for s in design.sheets if s.id == page.sheet),
                 design.sheets[0] if design.sheets else ir.Sheet())
    chosen = [comp for comp in sheet.components if comp.ref in set(page.refs)]
    local = ir.Sheet(id=sheet.id, components=chosen, nets=[], ports=[],
                     constraints=[])
    merged = dict(poses)
    merged.update({ref: pose for ref, pose in page.poses.items()})
    return model.component_geometry_sheet(local, symbols, merged)


def _wires_of(page: pages.PageView) -> list[dict[str, Any]]:
    return [w for w in page.wires if isinstance(w, Mapping)]


def _segments(wires: list[dict[str, Any]]) -> list[tuple[str, Point, Point]]:
    out: list[tuple[str, Point, Point]] = []
    for wire in wires:
        net = str(wire.get("net") or "")
        pts: list[Point] = []
        for raw in wire.get("points") or []:
            if isinstance(raw, (list, tuple)) and len(raw) >= 2:
                try:
                    pts.append(Point(float(raw[0]), float(raw[1])))
                except (TypeError, ValueError):
                    continue
        for a, b in zip(pts, pts[1:]):
            out.append((net, a, b))
    return out


def _run_page_drc(design: ir.Design, pmap: pages.PageMap,
                  symbols: Mapping[str, Any], poses: Mapping[str, Any],
                  cfg: dict[str, float]) -> tuple[list[dict], list[dict], dict[str, Any]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    stats = {"pages": len(pmap.pages), "components": 0, "wires": 0,
             "labels": 0, "body_overlaps": 0, "out_of_page": 0,
             "wire_out_of_page": 0, "wire_body_hits": 0,
             "foreign_pin_hits": 0}
    # Structural page-map problems.
    for issue in pmap.issues:
        if "duplicate page id" in issue:
            errors.append(_finding("PDRC-008", "error", issue, page=None))
        elif "component(s) have no page" in issue:
            errors.append(_finding("PDRC-007", "error", issue, page=None))
        elif "port" in issue:
            warnings.append(_finding("PERC-003", "warning", issue, page=None))
        else:
            warnings.append(_finding("PDRC-010", "warning", issue, page=None))
    for wire_index in pmap.unassigned_wires:
        errors.append(_finding(
            "PDRC-004", "error",
            "wire[%d] has no page assignment in a %d-page design"
            % (wire_index, len(pmap.pages)), page=None,
            data={"wire": wire_index}))
        stats["wire_out_of_page"] += 1
    for label_owner in pmap.unassigned_labels:
        errors.append(_finding(
            "PDRC-010", "error",
            "label %r cannot be attributed to a page" % label_owner, page=None))

    for page in pmap.pages:
        if page.w < cfg["min_page"] or page.h < cfg["min_page"]:
            errors.append(_finding(
                "PDRC-009", "error",
                "page %r has invalid size %.2fx%.2f cells" % (page.id, page.w, page.h),
                page=page))
        margin = max(0.0, float(page.margin))
        if min(page.w, page.h) <= 2.0 * margin:
            errors.append(_finding(
                "PDRC-009", "error",
                "page %r margin %.2f leaves no content area (page %.2fx%.2f)"
                % (page.id, margin, page.w, page.h), page=page))
        geoms = _page_geoms(design, page, symbols, poses) if symbols else {}
        stats["components"] += len(geoms)
        content_rect = page.content_rect()
        # ---- component bbox inside the page ----
        for geom in geoms.values():
            rect = geom.bbox_rect
            if not (content_rect.x0 - cfg["page_tol"] <= rect.x0
                    and content_rect.y0 - cfg["page_tol"] <= rect.y0
                    and rect.x1 <= content_rect.x1 + cfg["page_tol"]
                    and rect.y1 <= content_rect.y1 + cfg["page_tol"]):
                stats["out_of_page"] += 1
                errors.append(_finding(
                    "PDRC-001", "error",
                    "%s bbox (%s) leaves the content area of page %r "
                    "(%.2f..%.2f, %.2f..%.2f)"
                    % (geom.ref, rect.as_tuple(), page.id,
                       content_rect.x0, content_rect.x1,
                       content_rect.y0, content_rect.y1),
                    page=page, refs=[geom.ref], location=rect.center.as_tuple()))
        # ---- body overlap on this page ----
        if symbols:
            items = sorted(geoms.values(), key=lambda g: g.ref)
            for i in range(len(items)):
                for j in range(i + 1, len(items)):
                    a, b = items[i], items[j]
                    ra = a.body_rect or a.bbox_rect
                    rb = b.body_rect or b.bbox_rect
                    if rects_overlap(ra, rb, margin=cfg["body_clearance"]):
                        stats["body_overlaps"] += 1
                        errors.append(_finding(
                            "PDRC-002", "error",
                            "%s and %s bodies overlap on page %r "
                            "(clearance %.3g cells)"
                            % (a.ref, b.ref, page.id, cfg["body_clearance"]),
                            page=page, refs=[a.ref, b.ref],
                            location=ra.center.as_tuple()))
        # ---- wires on this page ----
        wires = _wires_of(page)
        stats["wires"] += len(wires)
        stats["labels"] += len(page.labels) + len(page.net_labels)
        pin_points: list[tuple[str, Point, str]] = []
        for geom in geoms.values():
            for name, point in geom.pins.items():
                pin_points.append(("%s.%s" % (geom.ref, name), point,
                                   _pin_net(design, page, geom.ref, name)))
        for net, a, b in _segments(wires):
            for point in (a, b):
                if not page.contains(point.x, point.y, cfg["page_tol"]):
                    stats["wire_out_of_page"] += 1
                    errors.append(_finding(
                        "PDRC-003", "error",
                        "wire on net %r leaves page %r (%.2fx%.2f) at (%.2f,%.2f)"
                        % (net, page.id, page.w, page.h, point.x, point.y),
                        page=page, nets=[net], location=point.as_tuple()))
                    break
            for geom in geoms.values():
                body = geom.body_rect
                if body is None:
                    continue
                shrink = min(0.01, max(0.0, min(body.width, body.height) * 0.05))
                probe = body.expand(-shrink) if shrink else body
                if probe.width <= 0 or probe.height <= 0:
                    continue
                if segment_rect_intersects(a, b, probe):
                    stats["wire_body_hits"] += 1
                    errors.append(_finding(
                        "PDRC-005", "error",
                        "wire on net %r crosses the body of %s on page %r"
                        % (net, geom.ref, page.id), page=page,
                        refs=[geom.ref], nets=[net],
                        location=body.center.as_tuple()))
            for key, point, pin_net in pin_points:
                if pin_net == net:
                    continue
                if point_segment_distance(point, a, b) <= cfg["pin_tol"]:
                    stats["foreign_pin_hits"] += 1
                    if not pin_net:
                        # A pin that belongs to no net (e.g. an unused dynamic
                        # IC pin) is not in the netlist; the v2 DRC does not
                        # model it either.  Report contact as a warning, not a
                        # short against a foreign net.
                        warnings.append(_finding(
                            "PDRC-006", "warning",
                            "wire on net %r touches unconnected pin %s on page %r"
                            % (net, key, page.id), page=page,
                            refs=[key], nets=[net],
                            location=point.as_tuple()))
                        continue
                    errors.append(_finding(
                        "PDRC-006", "error",
                        "wire on net %r touches foreign pin %s (net %r) on page %r"
                        % (net, key, pin_net, page.id), page=page,
                        refs=[key], nets=[net], location=point.as_tuple()))
        # ---- label centres must be inside the page ----
        for label in page.labels + page.net_labels:
            try:
                x, y = float(label.get("x", 0.0)), float(label.get("y", 0.0))
            except (TypeError, ValueError):
                continue
            if not page.contains(x, y, cfg["page_tol"]):
                errors.append(_finding(
                    "PDRC-003", "error",
                    "label %r sits outside page %r at (%.2f,%.2f)"
                    % (label.get("owner") or label.get("net") or label.get("text"),
                       page.id, x, y), page=page,
                    location=(x, y)))
    return errors, warnings, stats


def _pin_net(design: ir.Design, page: pages.PageView, ref: str, pin: str) -> str:
    for sheet in design.sheets:
        if sheet.id != page.sheet:
            continue
        for net in sheet.nets:
            for item in net.pins:
                if item.component == ref and str(item.pin) == str(pin):
                    return net.name
    return ""


RAIL_NAMES = {"0", "GND", "AGND", "DGND", "VSS", "VCC", "VDD", "VBAT",
              "AVDD", "DVDD", "V+", "V-", "VEE"}
RAIL_PREFIXES = ("VCC", "VDD", "VSS", "VEE", "VBAT", "AVDD", "DVDD", "V+")


def _rail_nets(design: ir.Design) -> set[str]:
    """Nets that may cross pages without an off-page connector (power rails)."""
    out: set[str] = set()
    for sheet in design.sheets:
        for net in sheet.nets:
            if net.klass in ("power", "ground", "rail"):
                out.add(net.name)
            elif str(net.name) in RAIL_NAMES or str(net.name).startswith(RAIL_PREFIXES):
                out.add(net.name)
    return out


def _run_page_erc(design: ir.Design, pmap: pages.PageMap
                  ) -> tuple[list[dict], list[dict], dict[str, Any]]:
    errors: list[dict] = []
    warnings: list[dict] = []
    net_map = pages.net_page_map(design, pmap)
    rails = _rail_nets(design)
    declared_ports = {str(port.get("net") or "") for port in pmap.design_ports}
    declared_ports |= set(pmap.port_nets)
    page_net_labels: dict[str, set[str]] = {}
    for page in pmap.pages:
        page_net_labels[page.id] = {str(x.get("net") or "")
                                    for x in page.net_labels}
    stats = {"nets": len(net_map), "cross_page_nets": 0,
             "cross_page_connected": 0, "ports": 0}
    for net_name in sorted(net_map):
        page_ids = net_map[net_name]
        if len(page_ids) < 2:
            continue
        stats["cross_page_nets"] += 1
        if net_name in rails:
            stats["cross_page_connected"] += 1
            continue
        has_port = net_name in declared_ports
        labelled_everywhere = all(
            net_name in page_net_labels.get(pid, set()) for pid in page_ids)
        if has_port or labelled_everywhere:
            stats["cross_page_connected"] += 1
            if not labelled_everywhere:
                missing = sorted(pid for pid in page_ids
                                 if net_name not in page_net_labels.get(pid, set())
                                 and not any(
                                     str(port.get("net") or "") == net_name
                                     and (port.get("page") or port.get("page_id")) == pid
                                     for port in pmap.design_ports + [
                                         p for pg in pmap.pages for p in pg.ports]))
                if missing:
                    warnings.append(_finding(
                        "PERC-001", "warning",
                        "cross-page net %r is connected by a port but page(s) %s "
                        "show no off-page connector" % (net_name, ", ".join(missing)),
                        page=None, nets=[net_name],
                        data={"pages": missing}))
            continue
        errors.append(_finding(
            "PERC-001", "error",
            "net %r spans pages %s but has no port / net label to connect them"
            % (net_name, ", ".join(sorted(page_ids))),
            page=None, nets=[net_name], data={"pages": sorted(page_ids)}))
    # Ports attached to pages must belong to that page.
    for page in pmap.pages:
        page_nets = {net for net, ids in net_map.items() if page.id in ids}
        for port in page.ports:
            net_name = str(port.get("net") or "")
            stats["ports"] += 1
            if page_nets and net_name not in page_nets:
                warnings.append(_finding(
                    "PERC-002", "warning",
                    "port %r (net %r) is attached to page %r but the net does "
                    "not appear there" % (port.get("name"), net_name, page.id),
                    page=page, nets=[net_name]))
    # Page completeness (multi-page only: the single-page special case keeps
    # the v2 behavior of a page id plus w/h).
    if pmap.multi:
        seen_numbers: list[int] = []
        for page in pmap.pages:
            if page.number is None:
                warnings.append(_finding(
                    "PERC-004", "warning",
                    "page %r has no page number" % page.id, page=page))
            else:
                seen_numbers.append(int(page.number))
            if not page.title_block:
                warnings.append(_finding(
                    "PERC-004", "warning",
                    "page %r has no title block" % page.id, page=page))
        if seen_numbers and len(set(seen_numbers)) != len(seen_numbers):
            warnings.append(_finding(
                "PERC-004", "warning",
                "duplicate page numbers: %s" % sorted(seen_numbers),
                page=None))
    return errors, warnings, stats


def _canonical_page_ir(design: ir.Design, placement: Mapping[str, Any],
                       symbols: Mapping[str, Any]
                       ) -> tuple[list[Any], list[str]]:
    """Build the canonical PageIR list and reconcile it with the DesignIR."""
    try:
        from .. import pages as canonical_pages
    except Exception as exc:  # noqa: BLE001 - PageIR module is part of the build
        return [], ["PageIR module unavailable: %s: %s" % (type(exc).__name__, exc)]
    try:
        page_list = canonical_pages.build_pages(
            design, placement=dict(placement) if placement else None,
            symbols=symbols or None)
    except Exception as exc:  # noqa: BLE001
        return [], ["PageIR build failed: %s: %s" % (type(exc).__name__, exc)]
    try:
        problems = canonical_pages.validate_page_ir(page_list, design)
    except Exception as exc:  # noqa: BLE001
        return page_list, ["PageIR validate failed: %s: %s"
                           % (type(exc).__name__, exc)]
    return page_list, list(problems)


def _page_field(page: Any, key: str, default: Any = None) -> Any:
    if isinstance(page, Mapping):
        return page.get(key, default)
    return getattr(page, key, default)


def _as_port_dict(port: Any) -> dict[str, Any]:
    if isinstance(port, Mapping):
        return dict(port)
    as_dict = getattr(port, "as_dict", None)
    if callable(as_dict):
        return as_dict()
    return {}


def run(design: ir.Design | Mapping[str, Any], placement: Any = None,
        routed: Any = None, labeled: Any = None, symbols: Any = None,
        config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run the page-IR gate (page-aware DRC + ERC).

    Returns a block shaped like the v2 DRC/ERC blocks plus ``pages`` and
    ``stats`` diagnostics.
    """
    d = model.as_design(design)
    reg = model.as_symbols(symbols)
    place = model.placement_dict(placement)
    route = model.routed_dict(routed)
    lab = model.labeled_dict(labeled)
    cfg = _cfg(config)
    pmap = pages.collect(d, placement=place, routed=route, labeled=lab)
    page_ir_list, page_ir_problems = _canonical_page_ir(d, place, reg)
    page_ir_errors = [model.violation(
        "PERC-005", "error", message, data={"page_ir": True})
        for message in page_ir_problems]
    page_ir_stats: dict[str, Any] = {"pages": len(page_ir_list),
                                     "problems": len(page_ir_problems),
                                     "markers": {}, "ports": {}}
    if page_ir_list:
        # The canonical PageIR is the source of truth for page size, poses and
        # off-page ports; overlay it onto the v2 page view before rule checks.
        by_index = list(pmap.pages)
        for index, canonical in enumerate(page_ir_list):
            page_id = str(_page_field(canonical, "id", "") or "")
            target = pmap.page(page_id) if page_id else None
            if target is None and index < len(by_index):
                target = by_index[index]
            if target is None:
                continue
            for key in ("w", "h", "margin", "frame", "number", "total"):
                value = _page_field(canonical, key)
                if value is not None:
                    setattr(target, key, value)
            title_block = _page_field(canonical, "title_block")
            if isinstance(title_block, Mapping) and title_block:
                target.title_block = dict(title_block)
            poses = _page_field(canonical, "poses")
            if isinstance(poses, Mapping) and poses:
                target.poses = {str(ref): dict(pose)
                                for ref, pose in poses.items()}
            ports = _page_field(canonical, "ports")
            if isinstance(ports, (list, tuple)) and ports:
                target.ports = [_as_port_dict(port) for port in ports]
                for port in target.ports:
                    net = str(port.get("net") or "")
                    if net:
                        pmap.port_nets.add(net)
        try:
            from .. import pages as canonical_pages
            page_ir_stats["markers"] = canonical_pages.marker_index(page_ir_list)
            page_ir_stats["ports"] = {
                net: [port.as_dict() for port in items]
                for net, items in canonical_pages.port_index(page_ir_list).items()}
        except Exception:  # noqa: BLE001 - indexes are diagnostics only
            pass
    poses = dict(place.get("poses") or {})
    poses.update(dict(route.get("poses") or {}))
    for comp in lab.get("components") or []:
        if isinstance(comp, Mapping) and comp.get("ref") not in poses:
            pose = comp.get("pose")
            if isinstance(pose, Mapping):
                poses[str(comp.get("ref"))] = dict(pose)
    drc_errors, drc_warnings, stats = _run_page_drc(d, pmap, reg, poses, cfg)
    erc_errors, erc_warnings, erc_stats = _run_page_erc(d, pmap)
    stats.update(erc_stats)
    stats["page_ir"] = page_ir_stats
    errors = drc_errors + erc_errors + page_ir_errors
    warnings = drc_warnings + erc_warnings
    status = "pass"
    if errors:
        status = "fail"
    elif not pmap.complete or not pmap.pages:
        status = "partial"
    return {
        "status": status,
        "errors": errors,
        "warnings": warnings,
        "rules": list(RULES),
        "checked": stats,
        "pages": [page.to_dict() for page in pmap.pages],
        "page_ir": page_ir_stats,
        "page_map": {"source": pmap.source, "multi": pmap.multi,
                     "complete": pmap.complete, "issues": list(pmap.issues),
                     "stats": pmap.stats()},
    }


def selftest() -> dict[str, Any]:
    """Non-vacuity proof: a two-page design with known page defects must fail.

    Built inline (no files, no solver): R1 on p1, R2 on p2, a wire that leaves
    p1, and a foreign-net wire on p2 that crosses R2.  The canonical PageIR
    builder supplies the off-page ports, so the rule proof is the geometric
    one (bbox / body crossing / foreign pin) -- a gate that only ever passes
    fails this check.
    """
    from ..symbols.spec import SymbolSpec

    spec = SymbolSpec.from_dict({
        "kind": "R", "class": "passive",
        "pins": [{"name": "1", "at": [-0.5, 0.0], "dir": "left"},
                 {"name": "2", "at": [0.5, 0.0], "dir": "right"}],
        "body": [{"op": "rect", "rect": [-0.2, -0.35, 0.2, 0.35]}],
        "bbox": [-0.5, -0.35, 0.5, 0.35],
    })
    design = ir.Design(version=3, sheets=[ir.Sheet(
        id="main",
        components=[ir.Component("R1", "R", ir.Pose(x=1.0, y=1.0)),
                    ir.Component("R2", "R", ir.Pose(x=1.0, y=1.0))],
        nets=[ir.Net("N", [ir.PinRef("R1", "1"), ir.PinRef("R2", "1")],
                      klass="analog")],
        ports=[], constraints=[])])
    placement = {
        "pages": [{"id": "main:p1", "sheet": "main", "w": 4.0, "h": 4.0,
                   "refs": ["R1"], "number": 1},
                  {"id": "main:p2", "sheet": "main", "w": 4.0, "h": 4.0,
                   "refs": ["R2"], "number": 2}],
        "page_of": {"R1": "main:p1", "R2": "main:p2"},
        "poses": {"R1": {"x": 1.0, "y": 1.0, "rot": 0, "mirror": 0},
                  "R2": {"x": 1.0, "y": 1.0, "rot": 0, "mirror": 0}},
    }
    routed = {
        "wires": [
            {"net": "N", "page": "main:p1",
             "points": [[5.0, 1.0], [1.0, 1.0]]},
            {"net": "N", "page": "main:p2",
             "points": [[0.5, 1.0], [2.5, 1.0]]},
            {"net": "X", "page": "main:p2",
             "points": [[0.5, 1.0], [3.5, 1.0]]},
        ],
        "junctions": [{"x": 1.0, "y": 1.0, "page": "main:p1"}],
        "opens": [], "page_of": {"R1": "main:p1", "R2": "main:p2"},
        "poses": placement["poses"],
    }
    labeled = {
        "labels": [{"owner": "R2", "kind": "designator", "text": "R2",
                   "x": 1.0, "y": 1.0, "anchor": "center"}],
        "net_labels": [], "ports": [], "wires": routed["wires"],
        "junctions": routed["junctions"], "opens": [],
        "page": {"id": "main:p1", "w": 4.0, "h": 4.0},
    }
    result = run(design, placement=placement, routed=routed, labeled=labeled,
                 symbols={"R": spec})
    found = {item["rule"] for item in result["errors"]}
    expected = {"PDRC-003", "PDRC-005", "PDRC-006"}
    problems = []
    for rule in sorted(expected):
        if rule not in found:
            problems.append("expected %s, got %s" % (rule, sorted(found)))
    return {"ok": not problems, "expected": sorted(expected),
            "found": sorted(found), "problems": problems,
            "errors": result["errors"], "warnings": result["warnings"]}


__all__ = ["PAGE_DRC_RULES", "PAGE_ERC_RULES", "RULES", "DEFAULTS", "run",
           "selftest"]