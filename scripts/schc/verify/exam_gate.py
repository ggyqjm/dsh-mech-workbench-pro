#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Native exam hard-error gate (v1 卷面硬伤 D1..D7) on page-local scenes.

The frozen v1 exam gate (``tools/exam_score.py``) reads a final-geometry
sidecar and counts the mistakes a grader sees at first glance.  v3 renders
through ``LabeledIR`` + the shared scene, so the same checks can be computed
from the *native* page scene instead of the legacy sidecar:

    D1  dangling wire endpoint       (= DRC-004 / exam hard)
    D2  pin not touched by its net   (= DRC-005 / exam hard)
    D3  label overlap (>5% smaller)  (exam hard)
    D4  label core crossed by wire   (exam hard)
    D5  label on component body      (exam hard)
    D6  free vertex off the 0.5 grid (score only in v1)
    D7  page wider than 10.05cm or cell < 0.55cm (exam hard)
    D8  wire crossings               (info)
    D9  a placed component has no designator label (v3 extension: the v2 label
        solver may drop every label when its full solve fails; a sheet without
        designators is not submittable)

Checks run per page on the exact scene rectangles (the same rects the SVG and
sidecar serialise), so this is a stronger check than the v1 estimate-based
readability counter.  The module imports render only inside the scene helper:
the analyse path (``exam_score``) stays render-free.
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import Point, Rect, segment_rect_intersects
from . import model, pages

DEFAULTS: dict[str, float] = {
    "pin_tol": 0.06,
    "endpoint_tol": 0.06,
    "grid": 0.5,
    "grid_tol": 0.025,
    "label_overlap_ratio": 0.05,
    "label_core": 0.15,
    "body_overlap_ratio": 0.02,
    "max_page_width_cm": 10.05,
    "min_cell_cm": 0.55,
    "crossing_weight": 0.2,
}

BLOCK_KINDS = {"Block", "Sum", "IC", "MIXER_RING", "HEADER", "R_array"}
NON_BODY_LABEL_KINDS = {"name", "glyph", "sign"}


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


def _style(labeled: Mapping[str, Any]) -> dict[str, float]:
    info = labeled.get("label_style") or {}
    styles = labeled.get("styles") or {}
    cell_cm = info.get("cell_cm") or styles.get("cell_cm") or 1.0
    size_pt = info.get("size_pt") or styles.get("font_size_pt") or 10.0
    return {"cell_cm": float(cell_cm), "size_pt": float(size_pt)}


def _scene(labeled: Mapping[str, Any], page: pages.PageView,
           config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build the shared render scene for one page (exact rects)."""
    from ..render import sidecar as render_sidecar

    try:
        return render_sidecar.build(dict(labeled), page=page.to_dict(),
                                    config=config)
    except TypeError:
        return render_sidecar.build(dict(labeled), page=page.to_dict())


def _component_geoms(labeled: Mapping[str, Any], symbols: Mapping[str, Any],
                     page: pages.PageView) -> dict[str, model.ComponentGeom]:
    reg = model.as_symbols(symbols)
    out: dict[str, model.ComponentGeom] = {}
    for comp in labeled.get("components") or []:
        if not isinstance(comp, Mapping):
            continue
        ref = str(comp.get("ref") or "")
        if ref not in set(page.refs):
            continue
        spec = reg.get(str(comp.get("kind") or ""))
        if spec is not None and getattr(spec, "dynamic_pins", None):
            from ..symbols.dynamic import expand_dynamic
            spec = expand_dynamic(spec, dict(comp.get("params") or {}))
        pose = model.pose_dict(comp.get("pose"))
        if spec is None:
            out[ref] = model.ComponentGeom(
                ref=ref, kind=str(comp.get("kind") or ""), pose=pose,
                body_rect=None,
                bbox_rect=Rect(pose["x"] - 0.5, pose["y"] - 0.5,
                               pose["x"] + 0.5, pose["y"] + 0.5))
            continue
        body = model.symbol_body_rect(spec)
        body_abs = model.transform_rect(body, pose) if body is not None else None
        pins: dict[str, Point] = {}
        for pin in spec.pins:
            at = pin.get("at") or [0.0, 0.0]
            pins[str(pin.get("name"))] = model.transform_point(
                Point(float(at[0]), float(at[1])), pose)
        out[ref] = model.ComponentGeom(
            ref=ref, kind=str(comp.get("kind") or ""), pose=pose,
            body_rect=body_abs,
            bbox_rect=model.transform_rect(spec.bbox_rect, pose), pins=pins)
    return out


def _segments(wires: Sequence[Mapping[str, Any]]) -> list[tuple[str, Point, Point]]:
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


def _dist_seg(point: Point, a: Point, b: Point) -> float:
    dx, dy = b.x - a.x, b.y - a.y
    length2 = dx * dx + dy * dy
    if length2 <= 1e-12:
        return point.distance_to(a)
    t = max(0.0, min(1.0, ((point.x - a.x) * dx + (point.y - a.y) * dy) / length2))
    return point.distance_to(Point(a.x + t * dx, a.y + t * dy))


def _overlap(a: Rect, b: Rect) -> float:
    w = min(a.x1, b.x1) - max(a.x0, b.x0)
    h = min(a.y1, b.y1) - max(a.y0, b.y0)
    return max(0.0, w) * max(0.0, h)


def _label_rects(scene: Mapping[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for label in scene.get("labels") or []:
        rect = label.get("rect")
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            rows.append({"owner": label.get("owner"), "kind": label.get("kind"),
                         "text": label.get("text"),
                         "rect": Rect(float(rect[0]), float(rect[1]),
                                      float(rect[2]), float(rect[3]))})
    for label in scene.get("net_labels") or []:
        rect = label.get("rect")
        if isinstance(rect, (list, tuple)) and len(rect) == 4:
            rows.append({"owner": label.get("net"), "kind": "net",
                         "text": label.get("text"),
                         "net": label.get("net"),
                         "symbol": label.get("symbol"),
                         "rect": Rect(float(rect[0]), float(rect[1]),
                                      float(rect[2]), float(rect[3]))})
    return rows


def _pin_net_map(design: ir.Design, page: pages.PageView) -> dict[str, str]:
    out: dict[str, str] = {}
    for sheet in design.sheets:
        if sheet.id != page.sheet:
            continue
        for net in sheet.nets:
            for pin in net.pins:
                out["%s.%s" % (pin.component, pin.pin)] = net.name
    return out


def analyse_page(design: ir.Design, page: pages.PageView,
                 labeled: Mapping[str, Any], symbols: Mapping[str, Any],
                 cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run the v1 exam hard checks on one page scene."""
    c = _cfg(cfg)
    style = _style(labeled)
    hard: list[str] = []
    soft: list[str] = []
    details: dict[str, Any] = {"page": page.id, "labels": 0, "crossings": 0,
                               "label_overlap": [], "label_on_wire": [],
                               "label_on_body": [], "dangling": [],
                               "pin_gaps": [], "off_grid": []}
    defects = 0
    try:
        scene = _scene(labeled, page, cfg)
    except Exception as exc:  # noqa: BLE001 - a gate must name the failure
        hard.append("scene-unavailable: %s: %s" % (type(exc).__name__, exc))
        return {"page": page.id, "status": "error", "hard": hard, "soft": soft,
                "details": details, "score": 0.0}

    geoms = _component_geoms(labeled, symbols, page)
    wires = [dict(w) for w in (labeled.get("wires") or [])
             if isinstance(w, Mapping)]
    segments = _segments(wires)
    labels = _label_rects(scene)
    details["labels"] = len(labels)
    pin_net = _pin_net_map(design, page)

    # ---- D9 every placed component carries its designator -----------------
    designator_owners = {str(item.get("owner"))
                         for item in (scene.get("labels") or [])
                         if str(item.get("kind")) == "designator"}
    missing_designators = sorted(ref for ref in geoms
                                 if ref not in designator_owners)
    if missing_designators:
        hard.append("D9 missing-designator=%d" % len(missing_designators))
        details["missing_designators"] = missing_designators
        defects += 6 * len(missing_designators)

    # ---- D1 dangling endpoints ----
    anchors: list[tuple[str, Point]] = []
    for geom in geoms.values():
        for name, point in geom.pins.items():
            key = "%s.%s" % (geom.ref, name)
            anchors.append((pin_net.get(key, ""), point))
    for item in labeled.get("opens") or []:
        if isinstance(item, Mapping):
            anchors.append((str(item.get("net") or ""),
                            Point(float(item.get("x", 0.0)), float(item.get("y", 0.0)))))
    for item in labeled.get("net_labels") or []:
        if isinstance(item, Mapping):
            anchors.append((str(item.get("net") or ""),
                            Point(float(item.get("x", 0.0)), float(item.get("y", 0.0)))))
    seen_ports: set[tuple[str, float, float]] = set()
    for port in list(page.ports or []) + list(scene.get("ports") or []):
        if isinstance(port, Mapping) and "x" in port and "y" in port:
            px, py = float(port["x"]), float(port["y"])
            key = (str(port.get("net") or ""), round(px, 6), round(py, 6))
            if key in seen_ports:
                continue
            seen_ports.add(key)
            anchors.append((key[0], Point(px, py)))
            # The router's page-port lead reaches from the frame border to an
            # interior terminal; both ends belong to the port anchor.
            side = str(port.get("side") or "")
            inward = 0.35
            ix, iy = px, py
            if side == "left": ix += inward
            elif side == "right": ix -= inward
            elif side == "bottom": iy += inward
            elif side == "top": iy -= inward
            if (side in ("left", "right", "top", "bottom")):
                anchors.append((key[0], Point(ix, iy)))
    dangling: list[list[float]] = []
    for index, (net, a, b) in enumerate(segments):
        for point in (a, b):
            anchored = any((name == "" or name == net)
                           and point.distance_to(anchor) <= c["endpoint_tol"]
                           for name, anchor in anchors)
            if not anchored:
                for other_index, (other_net, oa, ob) in enumerate(segments):
                    if other_index == index or other_net != net:
                        continue
                    if _dist_seg(point, oa, ob) <= c["endpoint_tol"]:
                        anchored = True
                        break
            if not anchored:
                item = [round(point.x, 3), round(point.y, 3)]
                if item not in dangling:
                    dangling.append(item)
    if dangling:
        hard.append("D1 dangling=%d" % len(dangling))
    details["dangling"] = dangling
    defects += 18 * len(dangling)

    # ---- D2 pin gaps (v1 semantics: nearest wire, any net) ----
    # A net with exactly one pin is an intentional open terminal when the
    # spec says open_ports; its pin needs no wire (v1 drew an open marker,
    # native may not draw a stub).  Do not count it as a pin gap.
    open_ports = bool(getattr(design, "styles", {}).get("open_ports"))
    single_pin_nets = {str(net.name) for sheet in design.sheets
                       for net in sheet.nets if len(net.pins) == 1}
    gaps: list[str] = []
    for geom in geoms.values():
        for name, point in geom.pins.items():
            key = "%s.%s" % (geom.ref, name)
            # Pins that are not part of any net (unused/NC symbol pins) must
            # not be asked for a wire; only connected pins participate in D2.
            if key not in pin_net:
                continue
            # A net with a single pin is an intentional open terminal: no
            # wire can reach another pin, and the router deliberately draws no
            # floating stub for it.
            if pin_net.get(key) in single_pin_nets:
                continue
            best = min((_dist_seg(point, a, b) for _wn, a, b in segments),
                       default=float("inf"))
            if best > c["pin_tol"]:
                gaps.append(key)
    if gaps:
        hard.append("D2 pin-gap=%d" % len(gaps))
    details["pin_gaps"] = gaps
    defects += 18 * len(gaps)

    # ---- D3 label overlaps ----
    overlaps: list[tuple[int, int]] = []
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            area = _overlap(labels[i]["rect"], labels[j]["rect"])
            if area <= 0:
                continue
            smaller = min(labels[i]["rect"].width * labels[i]["rect"].height,
                          labels[j]["rect"].width * labels[j]["rect"].height)
            if smaller > 0 and area / smaller > c["label_overlap_ratio"]:
                overlaps.append((i, j))
    if overlaps:
        hard.append("D3 label-overlap=%d" % len(overlaps))
        details["label_overlap"] = [[labels[i].get("owner"), labels[j].get("owner")]
                                    for i, j in overlaps]
    defects += 10 * len(overlaps)

    # ---- D4 label core on wire ----
    # Power/ground net labels are rendered as rail symbols (supply bar /
    # ground ladder): their name text is part of the symbol attached to the
    # rail, so the rail's own segment is not a "wire crossing the label".
    # Every other segment (including another net's wire) is still checked.
    on_wire: list[str] = []
    for item in labels:
        rect = item["rect"]
        dx, dy = rect.width * c["label_core"], rect.height * c["label_core"]
        core = Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 - dx, rect.y1 - dy)
        if core.width <= 0 or core.height <= 0:
            continue
        symbol = str(item.get("symbol") or "")
        net = str(item.get("net") or "")
        hit = False
        for seg_net, a, b in segments:
            if symbol and seg_net == net:
                continue
            if segment_rect_intersects(a, b, core):
                hit = True
                break
        if hit:
            on_wire.append(str(item.get("owner")))
    if on_wire:
        hard.append("D4 label-on-wire=%d" % len(on_wire))
        details["label_on_wire"] = on_wire
    defects += 4 * len(on_wire)

    # ---- D5 label on body (pins excluded, blocks exempt) ----
    on_body: list[str] = []
    for item in labels:
        if str(item.get("kind")) in NON_BODY_LABEL_KINDS:
            continue
        rect = item["rect"]
        centre = rect.center
        skip = False
        for geom in geoms.values():
            body = geom.body_rect
            if body is None:
                continue
            if str(geom.kind) in BLOCK_KINDS and body.contains(centre):
                skip = True
                break
            if _overlap(rect, body) > c["body_overlap_ratio"] * max(
                    1e-6, rect.width * rect.height):
                skip = True
                break
        if skip:
            on_body.append(str(item.get("owner")))
    if on_body:
        hard.append("D5 label-on-body=%d" % len(on_body))
        details["label_on_body"] = on_body
    defects += 4 * len(on_body)

    # ---- D6 off-grid free vertices (soft, v1 score only) ----
    grid = c["grid"]
    off: list[list[float]] = []
    pin_points = [p for geom in geoms.values() for p in geom.pins.values()]
    for _net, a, b in segments:
        for point in (a, b):
            if any(point.distance_to(p) <= c["pin_tol"] for p in pin_points):
                continue
            if any(point.distance_to(Point(float(x), float(y))) <= c["pin_tol"]
                   for x, y in ((float(o.get("x", 0)), float(o.get("y", 0)))
                                for o in (labeled.get("opens") or [])
                                if isinstance(o, Mapping))):
                continue
            if abs(point.x / grid - round(point.x / grid)) > c["grid_tol"] or \
                    abs(point.y / grid - round(point.y / grid)) > c["grid_tol"]:
                item = [round(point.x, 3), round(point.y, 3)]
                if item not in off:
                    off.append(item)
    details["off_grid"] = off[:16]
    if off:
        soft.append("D6 off-grid=%d" % len(off))
    defects += min(len(off), 10)

    # ---- D7 page width / cell size ----
    width_cm = page.w * style["cell_cm"]
    if width_cm > c["max_page_width_cm"] + 1e-9:
        hard.append("D7 page-wide=%.2fcm" % width_cm)
        defects += 10
    if 0 < style["cell_cm"] < c["min_cell_cm"] - 1e-9:
        hard.append("D7 cell=%.2fcm" % style["cell_cm"])
        defects += 10

    # ---- D8 crossings (info) ----
    def _cross(a: Point, b: Point, c0: Point, d0: Point) -> bool:
        rx, ry = b.x - a.x, b.y - a.y
        sx, sy = d0.x - c0.x, d0.y - c0.y
        den = rx * sy - ry * sx
        if abs(den) < 1e-12:
            return False
        t = ((c0.x - a.x) * sy - (c0.y - a.y) * sx) / den
        u = ((c0.x - a.x) * ry - (c0.y - a.y) * rx) / den
        return -1e-9 <= t <= 1 + 1e-9 and -1e-9 <= u <= 1 + 1e-9

    crossings = 0
    for i in range(len(segments)):
        for j in range(i + 1, len(segments)):
            if segments[i][0] == segments[j][0]:
                continue
            if _cross(segments[i][1], segments[i][2], segments[j][1], segments[j][2]):
                crossings += 1
    details["crossings"] = crossings
    score = max(0.0, 100.0 - defects - c["crossing_weight"] * crossings)
    return {"page": page.id, "status": "pass" if not hard else "fail",
            "hard": hard, "soft": soft, "details": details,
            "score": round(score, 1),
            "page_cm": round(width_cm, 4), "cell_cm": style["cell_cm"]}


def run(design: ir.Design | Mapping[str, Any], labeled: Any,
        symbols: Any, pmap: pages.PageMap | None = None,
        config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run the native exam hard checks on every page of a labeled figure."""
    d = model.as_design(design)
    lab = model.labeled_dict(labeled)
    reg = model.as_symbols(symbols)
    pmap = pmap or pages.collect(d, labeled=lab)
    rows = [analyse_page(d, page, pages.slice_labeled(lab, page, pmap), reg, config)
            for page in pmap.pages]
    hard_rows = [row for row in rows if row.get("hard")]
    hard: list[str] = []
    for row in rows:
        for item in row.get("hard") or []:
            hard.append("%s: %s" % (row["page"], item) if len(rows) > 1 else item)
    return {
        "status": "pass" if not hard else "fail",
        "hard": hard,
        "pages": rows,
        "page_cm": [row.get("page_cm") for row in rows],
        "cell_cm": rows[0].get("cell_cm") if rows else None,
        "score": min((row.get("score", 0.0) for row in rows), default=0.0),
    }


def selftest() -> dict[str, Any]:
    """Non-vacuity proof: a labeled figure with D1/D2/D5 defects must fail."""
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
        components=[ir.Component("R1", "R", ir.Pose(x=1.0, y=1.0))],
        nets=[ir.Net("N", [ir.PinRef("R1", "1"), ir.PinRef("R1", "2")],
                      klass="analog")],
        ports=[], constraints=[])])
    labeled = {
        "page": {"id": "main", "sheet": "main", "w": 4.0, "h": 4.0},
        "pages": [{"id": "main", "sheet": "main", "w": 4.0, "h": 4.0,
                   "refs": ["R1"]}],
        "page_of": {"R1": "main"},
        "components": [{"ref": "R1", "kind": "R",
                        "pose": {"x": 1.0, "y": 1.0, "rot": 0, "mirror": 0}}],
        "symbols": {"R": spec.as_dict()},
        "nets": [{"name": "N", "class": "analog",
                  "pins": ["R1.1", "R1.2"]}],
        "wires": [{"net": "N", "page": "main",
                   "points": [[0.5, 1.0], [0.5, 2.4]]}],
        "junctions": [], "opens": [], "net_labels": [], "ports": [],
        "labels": [{"owner": "R1", "kind": "designator", "text": "R1",
                   "x": 1.0, "y": 1.0, "anchor": "center"}],
            "label_style": {"family": "serif", "size_pt": 10.0, "cell_cm": 1.0},
    }
    result = run(design, labeled, {"R": spec})
    hard = " ".join(result.get("hard") or [])
    expected = {"D1", "D2", "D5"}
    problems = [name for name in sorted(expected) if name not in hard]
    return {"ok": not problems, "expected": sorted(expected), "hard": hard,
            "problems": ["missing " + name for name in problems],
            "pages": result.get("pages")}


__all__ = ["DEFAULTS", "BLOCK_KINDS", "analyse_page", "run", "selftest"]