#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Global label solver for schematic v3 (contract §3/§4).

Two entry points:

* ``solve(design, routed, symbols, config)`` — single page, unchanged v2
  behaviour; if ``routed["pages"]`` carries a multi-page PageIR list it
  dispatches to :func:`solve_pages`.
* ``solve_pages(...)`` — solve each PageIR page independently with that page's
  poses/wires/junctions/ports, attach ``page=<id>`` to every label and merge
  the per-page results into ``LabeledIR["pages"]``.

Pipeline::

    tasks -> candidate surfaces -> conflict graph -> exact cover (DFS)
          -> optional local-search repair -> font-scale escalation

The solver is deterministic: ordering, candidate costs and repair seeds never
depend on hash randomisation.  Every returned LabeledIR is checked with
``conflicts.validate_labeled``; acceptance requires zero label overlaps and
zero labels crossing a wire.
"""
from __future__ import annotations

import copy
import math
import random
from typing import Any, Iterable

from ..geometry import EPS, Point, Rect
from .annotations import (annotation_rects, build_page_annotations, content_rect)
from .candidates import (build_component_candidates, build_net_candidates,
                         face_order_for)
from .conflicts import (Obstacles, candidate_conflicts, candidate_valid, candidates_conflict,
                        junction_points, validate_labeled, wire_segments_from_routed)
from .metrics import TextStyle, resolve_text_style, scaled_style
from .model import LabelCandidate, LabelTask
from .transform import (attr, pose_dict, spec_pin_points, spec_with_params,
                        transform_point, world_bbox, world_ink_bbox)

DEFAULT_CONFIG: dict[str, Any] = {
    "font_size_pt": None,
    "font_family": None,
    "cell_cm": None,
    "face_gap": 0.22,
    "wire_label_gap": 0.18,
    "label_gap": 0.08,
    "clearance": 0.045,
    "page_margin": None,
    "page_y_axis": "up",
    "font_scales": (1.0, 0.92, 0.84, 0.76),
    "max_steps": 40000,
    "local_search_iters": 500,
    "page": None,
    "auto_page": True,
    "page_growth": (0.0, 2.0),
    "theme": None,
    "page_annotations": True,
    "page_number_format": None,
    "page_index": 1,
    "page_total": 1,
}


# ---------------------------------------------------------------------------
# Small adapters that accept both dataclass and dict IRs
# ---------------------------------------------------------------------------
def _cfg(config: dict | None) -> dict[str, Any]:
    out = dict(DEFAULT_CONFIG)
    out.update(dict(config or {}))
    return out


def _sheet_of(design: object, sheet_id: str | None = None) -> object:
    if isinstance(design, dict):
        sheets = design.get("sheets") or []
        if not sheets:
            return {"components": [], "nets": [], "ports": [], "id": "main"}
        if sheet_id:
            for sheet in sheets:
                if str(attr(sheet, "id", "")) == str(sheet_id):
                    return sheet
        return sheets[0]
    if hasattr(design, "sheet"):
        try:
            return design.sheet(sheet_id) if sheet_id else design.sheet()
        except KeyError:
            return getattr(design, "sheets", [])[0]
    return design


def _styles_of(design: object) -> dict[str, Any]:
    if isinstance(design, dict):
        raw = design.get("styles")
    else:
        raw = getattr(design, "styles", None)
    if isinstance(raw, dict):
        return dict(raw)
    if raw is None:
        return {}
    return {key: getattr(raw, key) for key in
            ("theme", "page", "grid", "font_family", "font_size_pt", "cell_cm",
             "wire_width_pt", "symbol_width_pt", "frame", "margin",
             "font_metrics", "title_block")
            if getattr(raw, key, None) is not None}


def _components(sheet: object) -> list[object]:
    return list(attr(sheet, "components", []) or [])


def _nets(sheet: object) -> list[object]:
    return list(attr(sheet, "nets", []) or [])


def _ports(sheet: object) -> list[object]:
    return list(attr(sheet, "ports", []) or [])


def _get_symbol(symbols: object, kind: str) -> object | None:
    if symbols is None:
        return None
    if isinstance(symbols, dict):
        return symbols.get(kind)
    if isinstance(symbols, (list, tuple)):
        for item in symbols:
            if str(attr(item, "kind", "")) == str(kind):
                return item
        return None
    getter = getattr(symbols, "get", None)
    if callable(getter):
        try:
            return getter(kind)
        except (KeyError, TypeError):
            return None
    items = getattr(symbols, "symbols", None)
    if isinstance(items, dict):
        return items.get(kind)
    return None


def _component_spec(symbols: object, comp: object) -> object | None:
    """SymbolSpec for one component, with dynamic-pin params applied."""
    spec = _get_symbol(symbols, str(attr(comp, "kind", "")))
    if spec is None:
        return None
    params = attr(comp, "params", {}) or {}
    return spec_with_params(spec, params if isinstance(params, dict) else {})


def _fmt_value(value: object) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _component_value(comp: object) -> str:
    params = attr(comp, "params", {}) or {}
    for key in ("value", "Value", "val", "VAL"):
        value = params.get(key) if isinstance(params, dict) else None
        if value is not None and str(value) != "":
            return _fmt_value(value)
    return ""


def _rail_pin_net_labels(sheet: object, routed: dict, symbols: object,
                         existing: list[dict[str, Any]],
                         page_y_axis: str = "up") -> list[dict[str, Any]]:
    """Synthetic net-label anchors for unwired power/ground nets.

    A supply net with a single pin (e.g. one resistor to VDD, no voltage
    source symbol) never reaches the router, so it has no wire polyline and
    therefore no net-label task.  The renderer still needs an anchor to draw
    the supply bar / ground ladder; return the extreme pin endpoint (highest
    for power, lowest for ground) as a net-label record.
    """
    existing_nets = {str(item.get("net", "")) for item in existing}
    wired = {str(w.get("net", "")) for w in (routed.get("wires") or [])}
    poses = routed.get("poses") or {}
    comp_map = {str(attr(comp, "ref", "")): comp
                for comp in (attr(sheet, "components", []) or [])}
    out: list[dict[str, Any]] = []
    for net in _nets(sheet):
        name = str(attr(net, "name", ""))
        klass = str(attr(net, "klass", ""))
        if klass not in ("power", "ground"):
            continue
        if not name or name in existing_nets or name in wired:
            continue
        points: list[Point] = []
        for pin_ref in attr(net, "pins", []) or []:
            ref = str(attr(pin_ref, "component", ""))
            pin_name = str(attr(pin_ref, "pin", ""))
            comp = comp_map.get(ref)
            if comp is None:
                continue
            pose = poses.get(ref) if isinstance(poses, dict) else None
            if pose is None:
                pose = attr(comp, "pose", None)
            spec = _component_spec(symbols, comp)
            if spec is None:
                continue
            for pname, local in spec_pin_points(spec):
                if pname == pin_name:
                    points.append(transform_point(local, pose, page_y_axis))
                    break
        if not points:
            continue
        if klass == "ground":
            pick = min(points, key=lambda p: (p.y, p.x))
        else:
            pick = max(points, key=lambda p: (p.y, -p.x))
        out.append({"net": name, "text": name,
                    "x": round(pick.x, 6), "y": round(pick.y, 6)})
    return out


def _wire_polylines(routed: dict, net_name: str) -> list[list[Point]]:
    out: list[list[Point]] = []
    for wire in routed.get("wires") or []:
        if str(wire.get("net", "")) != net_name:
            continue
        pts = [Point(float(p[0]), float(p[1])) for p in wire.get("points") or []]
        if len(pts) >= 2:
            out.append(pts)
    return out


# ---------------------------------------------------------------------------
# Page handling
# ---------------------------------------------------------------------------
def _page_from_mapping(raw: object) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    if "w" in raw and "h" in raw:
        out = dict(raw)
        out["w"] = float(raw["w"])
        out["h"] = float(raw["h"])
        out["unit"] = str(raw.get("unit", "cell"))
        out["margin"] = float(raw.get("margin", 0.30))
        return out
    return None


def _infer_page(routed: dict, sheet: object, symbols: object,
                page_y_axis: str) -> dict[str, Any]:
    xs: list[float] = []
    ys: list[float] = []
    for wire in routed.get("wires") or []:
        for p in wire.get("points") or []:
            xs.append(float(p[0]))
            ys.append(float(p[1]))
    poses = routed.get("poses") or {}
    for comp in _components(sheet):
        ref = str(attr(comp, "ref", ""))
        pose = poses.get(ref) if isinstance(poses, dict) else None
        if pose is None:
            pose = attr(comp, "pose", None)
        p = pose_dict(pose)
        xs.append(p["x"])
        ys.append(p["y"])
        spec = _component_spec(symbols, comp)
        if spec is not None:
            box = world_bbox(spec, p, page_y_axis)
            xs.extend([box.x0, box.x1])
            ys.extend([box.y0, box.y1])
    if not xs or not ys:
        return {"w": 12.0, "h": 16.0, "unit": "cell", "margin": 0.30}
    pad = 1.20
    x0, x1 = min(xs) - pad, max(xs) + pad
    y0, y1 = min(ys) - pad, max(ys) + pad
    return {"w": max(6.0, round(x1 - x0, 4)),
            "h": max(6.0, round(y1 - y0, 4)),
            "unit": "cell", "margin": 0.30}


def resolve_page(routed: dict, sheet: object, symbols: object,
                 config: dict | None = None) -> dict[str, Any]:
    """Resolve the drawing page (in cells) for label placement/rendering."""
    cfg = _cfg(config)
    explicit = _page_from_mapping(cfg.get("page"))
    if explicit is not None:
        return explicit
    sheet_id = str(routed.get("sheet_id", "main"))
    sizes = routed.get("sheet_sizes") or {}
    if isinstance(sizes, dict) and sizes:
        raw = sizes.get(sheet_id)
        if raw is None:
            raw = next(iter(sizes.values()))
        page = _page_from_mapping(raw)
        if page is not None:
            # Preserve the page margin written by placement (e.g. the wider
            # 0.75-cell band used for ported sheets).  Only an explicit
            # page_margin / margin override replaces it.
            if cfg.get("page_margin") is not None:
                page["margin"] = float(cfg["page_margin"])
            elif raw.get("margin") is None:
                if cfg.get("margin") is not None:
                    page["margin"] = float(cfg["margin"])
                else:
                    page["margin"] = 0.30
            return page
    return _infer_page(routed, sheet, symbols, str(cfg.get("page_y_axis", "up")))


# ---------------------------------------------------------------------------
# Task construction
# ---------------------------------------------------------------------------
def _build_tasks(sheet: object, routed: dict, symbols: object,
                 style: TextStyle, config: dict) -> tuple[list[LabelTask], dict[str, Rect]]:
    cfg = _cfg(config)
    page_y_axis = str(cfg.get("page_y_axis", "up"))
    poses = routed.get("poses") or {}
    tasks: list[LabelTask] = []
    bbox_map: dict[str, Rect] = {}
    for comp in _components(sheet):
        ref = str(attr(comp, "ref", ""))
        kind = str(attr(comp, "kind", ""))
        spec = _component_spec(symbols, comp)
        pose = poses.get(ref) if isinstance(poses, dict) else None
        if pose is None:
            pose = attr(comp, "pose", None)
        if spec is not None:
            bbox = world_bbox(spec, pose, page_y_axis)
        else:
            p = pose_dict(pose)
            bbox = Rect(p["x"] - 0.5, p["y"] - 0.5, p["x"] + 0.5, p["y"] + 0.5)
        bbox_map[ref] = bbox
        tasks.append(LabelTask(id="%s:designator" % ref, owner=ref,
                               kind="designator", text=ref, priority=100,
                               bbox=bbox, face_order=face_order_for(bbox, "designator")))
        value = _component_value(comp)
        if value and value != ref:
            tasks.append(LabelTask(id="%s:value" % ref, owner=ref,
                                   kind="value", text=value, priority=60,
                                   bbox=bbox, face_order=face_order_for(bbox, "value")))
    port_by_net: dict[str, str] = {}
    for port in _ports(sheet):
        net_name = str(attr(port, "net", ""))
        if net_name and net_name not in port_by_net:
            port_by_net[net_name] = str(attr(port, "name", net_name))
    for net in _nets(sheet):
        name = str(attr(net, "name", ""))
        klass = str(attr(net, "klass", "analog"))
        constraints = dict(attr(net, "constraints", {}) or {})
        text = ""
        if name in port_by_net:
            # The page port glyph already carries the port name and arrow.
            # Duplicating it as a net label on the wire was the source of the
            # "COUT" text sitting on top of a gate in the full-adder demo.
            continue
        if klass in ("power", "ground"):
            text = name
        elif constraints.get("label") or constraints.get("show_name"):
            raw = constraints.get("label")
            text = str(raw) if raw else name
        if not text:
            continue
        wires = _wire_polylines(routed, name)
        if not wires:
            continue
        tasks.append(LabelTask(id="net:%s" % name, owner="net:%s" % name,
                               kind="net", text=text, priority=40,
                               wire_points=wires))
    return tasks, bbox_map


def _components_payload(sheet: object, routed: dict) -> list[dict[str, Any]]:
    """Self-contained component records carried by LabeledIR for renderers."""
    poses = routed.get("poses") or {}
    out: list[dict[str, Any]] = []
    for comp in _components(sheet):
        ref = str(attr(comp, "ref", ""))
        pose = poses.get(ref) if isinstance(poses, dict) else None
        if pose is None:
            pose = attr(comp, "pose", None)
        params = attr(comp, "params", {}) or {}
        out.append({"ref": ref, "kind": str(attr(comp, "kind", "")),
                    "pose": pose_dict(pose),
                    "params": dict(params) if isinstance(params, dict) else {}})
    return out


def _symbols_payload(sheet: object, symbols: object) -> dict[str, dict[str, Any]]:
    """Embed the used SymbolSpecs so render/sidecar only need LabeledIR."""
    out: dict[str, dict[str, Any]] = {}
    for comp in _components(sheet):
        kind = str(attr(comp, "kind", ""))
        if kind in out:
            continue
        spec = _get_symbol(symbols, kind)
        if spec is None:
            continue
        as_dict = getattr(spec, "as_dict", None)
        out[kind] = as_dict() if callable(as_dict) else dict(spec)
    return out


def _ports_payload(sheet: object) -> list[dict[str, Any]]:
    """Preserve router-side port metadata (side/kind/preferred_*).

    The router chooses border slots from ``preferred_x/y`` computed from the
    pins on the page.  Dropping those fields here made labels/render fall back
    to alphabetical evenly-spaced slots, so arrows drifted away from the wire
    endpoints.  Keep every field the port carries.
    """
    out: list[dict[str, Any]] = []
    for port in _ports(sheet):
        if isinstance(port, dict):
            item = dict(port)
        else:
            as_dict = getattr(port, "as_dict", None)
            if callable(as_dict):
                try:
                    item = dict(as_dict())
                except Exception:  # noqa: BLE001
                    item = {}
            else:
                item = {}
            for key in ("name", "net", "direction", "side", "kind",
                        "preferred_x", "preferred_y", "x", "y", "page",
                        "sheet", "peers", "label"):
                value = attr(port, key, None)
                if value is not None:
                    item.setdefault(key, value)
        item["name"] = str(attr(item, "name", "") or "")
        item["net"] = str(attr(item, "net", "") or "")
        item["direction"] = str(attr(item, "direction", "passive") or "passive")
        out.append(item)
    return out


def _build_obstacles(sheet: object, routed: dict, symbols: object,
                     page: dict, style: TextStyle, config: dict) -> Obstacles:
    cfg = _cfg(config)
    page_y_axis = str(cfg.get("page_y_axis", "up"))
    poses = routed.get("poses") or {}
    symbol_rects: list[tuple[str, Rect]] = []
    for comp in _components(sheet):
        ref = str(attr(comp, "ref", ""))
        spec = _component_spec(symbols, comp)
        if spec is None:
            continue
        pose = poses.get(ref) if isinstance(poses, dict) else None
        if pose is None:
            pose = attr(comp, "pose", None)
        symbol_rects.append((ref, world_ink_bbox(spec, pose, page_y_axis)))
    theme = str(page.get("frame") or cfg.get("theme") or "").strip().lower() or None
    page_rect = content_rect(page, style, theme=theme)
    # The page annotations (fixed port names, page number, title block) are
    # placed independently of component labels; feed their exact text boxes to
    # the solver as unary obstacles so designators/values never sit on a port
    # name (the rendered scene is the source of truth).
    fixed_page = dict(page)
    if not fixed_page.get("ports"):
        fixed_page["ports"] = _ports_payload(sheet)
    try:
        anns = build_page_annotations(
            fixed_page, style, cfg,
            index=int(cfg.get("page_index", 1) or 1),
            total=int(cfg.get("page_total", 1) or 1),
            theme=str(cfg.get("theme") or "") or None)
        fixed_rects = [(str(aid), rect)
                       for aid, rect in annotation_rects(anns, style)
                       if str(aid)]
    except Exception:  # noqa: BLE001 - annotation geometry is optional here
        fixed_rects = []
    return Obstacles(symbol_rects=symbol_rects,
                     wire_segments=wire_segments_from_routed(routed),
                     junctions=junction_points(routed),
                     page_rect=page_rect,
                     fixed_rects=fixed_rects,
                     clearance=float(cfg.get("clearance", 0.045)))


def _candidates_for(task: LabelTask, style: TextStyle, config: dict) -> list[LabelCandidate]:
    if task.kind == "net":
        return build_net_candidates(task, style, config)
    return build_component_candidates(task, style, config)


def _filter_unary(candidates: list[LabelCandidate], obstacles: Obstacles,
                  owner: str | None) -> list[LabelCandidate]:
    good: list[LabelCandidate] = []
    valid = candidate_valid
    for cand in candidates:
        if valid(cand, obstacles, owner):
            good.append(cand)
    return good


# ---------------------------------------------------------------------------
# Exact search
# ---------------------------------------------------------------------------
def _compatible(cand: LabelCandidate, assigned: dict[str, LabelCandidate],
                margin: float, conflict=None) -> bool:
    if conflict is None:
        for other in assigned.values():
            if candidates_conflict(cand, other, margin):
                return False
        return True
    for other in assigned.values():
        if conflict(cand, other):
            return False
    return True


def _search(tasks: list[LabelTask], candidates: dict[str, list[LabelCandidate]],
            margin: float, max_steps: int,
            conflict=None) -> tuple[dict[str, LabelCandidate] | None, int]:
    """Chronological backtracking with MRV ordering (candidate count)."""
    # Component designators/values own the space around symbols; wire names
    # are secondary annotations.  Assigning designators first, then values,
    # then net labels also lets each value slot hug its own designator instead
    # of being stranded behind a long leader when another annotation moves.
    group = {"designator": 0, "value": 1, "net": 2}
    order = sorted(tasks, key=lambda t: (group.get(t.kind, 1),
                                         len(candidates.get(t.id, [])),
                                         -t.priority, t.id))
    assigned: dict[str, LabelCandidate] = {}
    steps = 0

    pair_slot_cache: dict[int, bool] = {}

    def _same_face_slot_exists(cand: LabelCandidate,
                               sibling_cands: list[LabelCandidate]) -> bool:
        key = id(cand)
        cached = pair_slot_cache.get(key)
        if cached is not None:
            return cached
        ok = False
        for vc in sibling_cands:
            if vc.face != cand.face or vc.leader is not None:
                continue
            blocked = (conflict(cand, vc) if conflict is not None
                       else candidates_conflict(cand, vc, margin))
            if not blocked:
                ok = True
                break
        pair_slot_cache[key] = ok
        return ok

    def _dynamic_cost(cand: LabelCandidate, task: LabelTask) -> float:
        cost = cand.cost
        # Non-leader placements are always preferred over a leader candidate
        # for the same label, even when the leader is short.
        if cand.leader is not None:
            cost += 25.0
        if task.kind in ("designator", "value") and task.owner:
            other_id = task.owner + (":value" if task.kind == "designator"
                                     else ":designator")
            other = assigned.get(other_id)
            if (task.kind == "designator" and other is None):
                sib = candidates.get(other_id)
                if sib and not _same_face_slot_exists(cand, sib):
                    # Choosing a face that has no room for the sibling value
                    # splits the pair across the symbol; steer the designator
                    # to a face where both labels can stay together.
                    cost += 3.50
            if other is not None:
                a = cand.rect
                b = other.rect
                dx = (a.x0 + a.x1) / 2.0 - (b.x0 + b.x1) / 2.0
                dy = (a.y0 + a.y1) / 2.0 - (b.y0 + b.y1) / 2.0
                distance = (dx * dx + dy * dy) ** 0.5
                if cand.face != other.face:
                    # A designator and its value sit on opposite sides of a
                    # symbol far too easily when the value's preferred face
                    # just outranks the designator's face: "10k" ends up above
                    # R1 while "R1" sits below, reading like the neighbour's
                    # value.  Make a cross-face split decisively expensive so
                    # the solver slides the pair side-by-side on one face.
                    cost += 2.40
                # Side-by-side/stacked labels within the same face stay
                # close; this keeps designator+value visually paired.
                cost += 0.55 * distance
        return cost

    def rec(pos: int) -> bool:
        nonlocal steps
        if pos >= len(order):
            return True
        task = order[pos]
        keyed = [((_dynamic_cost(c, task), c.cost, c.order), c)
                 for c in candidates.get(task.id, [])]
        keyed.sort(key=lambda item: item[0])

        for _key, cand in keyed:
            steps += 1
            if steps > max_steps:
                return False
            if not _compatible(cand, assigned, margin, conflict):
                continue
            assigned[task.id] = cand
            if rec(pos + 1):
                return True
            del assigned[task.id]
        return False

    if rec(0):
        return dict(assigned), steps
    return None, steps


def _conflict_count(cand: LabelCandidate, assigned: dict[str, LabelCandidate],
                    margin: float, conflict=None) -> int:
    if conflict is None:
        return sum(1 for other in assigned.values()
                   if other.label_id != cand.label_id
                   and candidates_conflict(cand, other, margin))
    return sum(1 for other in assigned.values()
               if other.label_id != cand.label_id and conflict(cand, other))


def _seg_rect_vec(np, ax, ay, bx, by, x0, y0, x1, y1):
    """Vectorized segment_rect_intersects with identical EPS semantics."""
    n = ax.shape[0]
    ok = np.ones(n, dtype=bool)
    if n == 0:
        return ok
    ok &= ~(((ax < x0 - EPS) & (bx < x0 - EPS))
            | ((ax > x1 + EPS) & (bx > x1 + EPS))
            | ((ay < y0 - EPS) & (by < y0 - EPS))
            | ((ay > y1 + EPS) & (by > y1 + EPS)))
    dx = bx - ax
    dy = by - ay
    t0 = np.zeros(n, dtype=float)
    t1 = np.ones(n, dtype=float)
    for p, q in ((-dx, ax - x0), (dx, x1 - ax),
                 (-dy, ay - y0), (dy, y1 - ay)):
        small = np.abs(p) < EPS
        ok &= ~(small & (q < -EPS))
        big = ~small
        r = q / np.where(big, p, 1.0)
        neg = big & (p < 0)
        pos = big & (p >= 0)
        ok &= ~(neg & (r > t1 + EPS))
        ok &= ~(pos & (r < t0 - EPS))
        t0 = np.where(neg & (r > t0), r, t0)
        t1 = np.where(pos & (r < t1), r, t1)
    return ok


def _segments_intersect_vec(np, ax, ay, bx, by, cx, cy, dx, dy):
    """Vectorized segments_intersect with identical orientation semantics."""
    if ax.shape[0] == 0:
        return np.zeros(0, dtype=bool)

    def orient(x1, y1, x2, y2, x3, y3):
        return (x2 - x1) * (y3 - y1) - (y2 - y1) * (x3 - x1)

    o1 = orient(ax, ay, bx, by, cx, cy)
    o2 = orient(ax, ay, bx, by, dx, dy)
    o3 = orient(cx, cy, dx, dy, ax, ay)
    o4 = orient(cx, cy, dx, dy, bx, by)
    proper = (((o1 > EPS) & (o2 < -EPS)) | ((o1 < -EPS) & (o2 > EPS))) & \
             (((o3 > EPS) & (o4 < -EPS)) | ((o3 < -EPS) & (o4 > EPS)))

    def on(o, x1, y1, x2, y2, px, py):
        return ((np.abs(o) <= EPS)
                & (np.minimum(x1, x2) - EPS <= px) & (px <= np.maximum(x1, x2) + EPS)
                & (np.minimum(y1, y2) - EPS <= py) & (py <= np.maximum(y1, y2) + EPS))

    touch = (on(o1, ax, ay, bx, by, cx, cy)
             | on(o2, ax, ay, bx, by, dx, dy)
             | on(o3, cx, cy, dx, dy, ax, ay)
             | on(o4, cx, cy, dx, dy, bx, by))
    return proper | touch


def _conflict_masks_vectorized(records: list[LabelCandidate], envelope: list,
                               margin: float):
    """Build pairwise conflict bitmasks with chunked numpy vectorization.

    Returns None when numpy is unavailable or a candidate has an unusual
    multi-segment leader (caller then uses the pure-Python path).
    """
    try:
        import numpy as np  # type: ignore
    except Exception:
        return None
    if not records:
        return []
    if any(len(rec._leader_segments) > 1 for rec in records):
        return None
    n = len(records)
    rx0 = np.array([rec.rect.x0 for rec in records], dtype=float)
    ry0 = np.array([rec.rect.y0 for rec in records], dtype=float)
    rx1 = np.array([rec.rect.x1 for rec in records], dtype=float)
    ry1 = np.array([rec.rect.y1 for rec in records], dtype=float)
    env = np.array(envelope, dtype=float)
    ex0, ey0, ex1, ey1 = env[:, 0], env[:, 1], env[:, 2], env[:, 3]
    label_codes = {}
    codes = np.empty(n, dtype=np.int64)
    for i, rec in enumerate(records):
        code = label_codes.get(rec.label_id)
        if code is None:
            code = len(label_codes)
            label_codes[rec.label_id] = code
        codes[i] = code
    has_l = np.zeros(n, dtype=bool)
    l1x = np.zeros(n, dtype=float)
    l1y = np.zeros(n, dtype=float)
    l2x = np.zeros(n, dtype=float)
    l2y = np.zeros(n, dtype=float)
    for i, rec in enumerate(records):
        segs = rec._leader_segments
        if segs:
            p1, p2 = segs[0]
            has_l[i] = True
            l1x[i], l1y[i] = p1.x, p1.y
            l2x[i], l2y[i] = p2.x, p2.y
    masks = [0] * n
    block_size = 512
    for r0 in range(0, n, block_size):
        r1 = min(n, r0 + block_size)
        valid = ((ex1[r0:r1, None] >= ex0[None, :] - EPS)
                 & (ex1[None, :] >= ex0[r0:r1, None] - EPS)
                 & (ey1[r0:r1, None] >= ey0[None, :] - EPS)
                 & (ey1[None, :] >= ey0[r0:r1, None] - EPS)
                 & (codes[r0:r1, None] != codes[None, :]))
        ri, cj = np.nonzero(valid)
        block = np.zeros((r1 - r0, n), dtype=bool)
        if ri.size:
            arx0 = rx0[r0:r1][ri]
            ary0 = ry0[r0:r1][ri]
            arx1 = rx1[r0:r1][ri]
            ary1 = ry1[r0:r1][ri]
            brx0 = rx0[cj]
            bry0 = ry0[cj]
            brx1 = rx1[cj]
            bry1 = ry1[cj]
            conf = ~((arx1 + margin < brx0 - EPS)
                     | (brx1 + margin < arx0 - EPS)
                     | (ary1 + margin < bry0 - EPS)
                     | (bry1 + margin < ary0 - EPS))
            rem = ~conf
            al = has_l[r0:r1][ri] & rem
            bl = has_l[cj] & rem
            if np.any(al):
                idx = np.nonzero(al)[0]
                hit = _seg_rect_vec(
                    np,
                    l1x[r0:r1][ri][idx], l1y[r0:r1][ri][idx],
                    l2x[r0:r1][ri][idx], l2y[r0:r1][ri][idx],
                    brx0[idx] - margin, bry0[idx] - margin,
                    brx1[idx] + margin, bry1[idx] + margin)
                conf[idx[hit]] = True
            rem = ~conf
            bl = has_l[cj] & rem
            if np.any(bl):
                idx = np.nonzero(bl)[0]
                hit = _seg_rect_vec(
                    np,
                    l1x[cj][idx], l1y[cj][idx], l2x[cj][idx], l2y[cj][idx],
                    arx0[idx] - margin, ary0[idx] - margin,
                    arx1[idx] + margin, ary1[idx] + margin)
                conf[idx[hit]] = True
            both = has_l[r0:r1][ri] & has_l[cj] & ~conf
            if np.any(both):
                idx = np.nonzero(both)[0]
                hit = _segments_intersect_vec(
                    np,
                    l1x[r0:r1][ri][idx], l1y[r0:r1][ri][idx],
                    l2x[r0:r1][ri][idx], l2y[r0:r1][ri][idx],
                    l1x[cj][idx], l1y[cj][idx],
                    l2x[cj][idx], l2y[cj][idx])
                conf[idx[hit]] = True
            if np.any(conf):
                block[ri[conf], cj[conf]] = True
        for k in range(r1 - r0):
            masks[r0 + k] = int.from_bytes(
                np.packbits(block[k], bitorder='little').tobytes(), 'little')
    return masks


def _local_search(tasks: list[LabelTask], candidates: dict[str, list[LabelCandidate]],
                  margin: float, seed: int = 42,
                  iterations: int = 8000, conflict=None) -> dict[str, LabelCandidate]:
    """Deterministic min-conflicts repair with several restarts.

    The pairwise conflict graph is compiled to integer bitmasks once per
    page; every conflict count in the hot loop is then a single
    ``int.bit_count()`` instead of repeated geometry predicates.
    """
    rng = random.Random(seed)
    records: list[LabelCandidate] = []
    by_label: dict[str, list[int]] = {}
    envelope: list[tuple[float, float, float, float]] = []
    for task in tasks:
        cands = candidates.get(task.id, [])
        if not cands:
            continue
        ids: list[int] = []
        for cand in cands:
            cid = len(records)
            records.append(cand)
            ids.append(cid)
            r = cand.rect
            x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1
            for p1, p2 in cand._leader_segments:
                x0 = min(x0, p1.x, p2.x)
                y0 = min(y0, p1.y, p2.y)
                x1 = max(x1, p1.x, p2.x)
                y1 = max(y1, p1.y, p2.y)
            envelope.append((x0 - margin, y0 - margin, x1 + margin, y1 + margin))
        by_label[task.id] = ids

    count = len(records)
    masks = [0] * count
    if conflict is None:
        masks = _conflict_masks_vectorized(records, envelope, margin)
    if masks is None:
        # Pure-Python fallback (also used for custom conflict predicates).
        masks = [0] * count
        from ..geometry import EPS as _EPS, Rect as _Rect
        from ..geometry import segment_rect_intersects as _sri
        from ..geometry import segments_intersect as _si
        rx0 = [rec.rect.x0 for rec in records]
        ry0 = [rec.rect.y0 for rec in records]
        rx1 = [rec.rect.x1 for rec in records]
        ry1 = [rec.rect.y1 for rec in records]
        pads = [_Rect(x0 - margin, y0 - margin, x1 + margin, y1 + margin)
                for x0, y0, x1, y1 in zip(rx0, ry0, rx1, ry1)]
        leaders = [rec._leader_segments for rec in records]
        label_ids = [rec.label_id for rec in records]
        if conflict is not None:
            sweep = sorted(range(count), key=lambda cid: (envelope[cid][0], cid))
            active: list[int] = []
            for cid in sweep:
                x0, y0, x1, y1 = envelope[cid]
                active = [other for other in active if envelope[other][2] >= x0 - EPS]
                cand_a = records[cid]
                for other in active:
                    ox0, oy0, ox1, oy1 = envelope[other]
                    if oy1 < y0 - EPS or y1 < oy0 - EPS:
                        continue
                    cand_b = records[other]
                    if cand_a.label_id == cand_b.label_id:
                        continue
                    if conflict(cand_a, cand_b):
                        masks[cid] |= 1 << other
                        masks[other] |= 1 << cid
                active.append(cid)
        else:
            sweep = sorted(range(count), key=lambda cid: (envelope[cid][0], cid))
            active = []
            for cid in sweep:
                x0, y0, x1, y1 = envelope[cid]
                active = [other for other in active if envelope[other][2] >= x0 - EPS]
                ax0, ay0, ax1, ay1 = rx0[cid], ry0[cid], rx1[cid], ry1[cid]
                al = leaders[cid]
                aid = label_ids[cid]
                for other in active:
                    ox0, oy0, ox1, oy1 = envelope[other]
                    if oy1 < y0 - EPS or y1 < oy0 - EPS:
                        continue
                    if aid == label_ids[other]:
                        continue
                    conflict_pair = False
                    if not (ax1 + margin < rx0[other] - _EPS
                            or rx1[other] + margin < ax0 - _EPS
                            or ay1 + margin < ry0[other] - _EPS
                            or ry1[other] + margin < ay0 - _EPS):
                        conflict_pair = True
                    else:
                        bl = leaders[other]
                        if al or bl:
                            if al:
                                bpad = pads[other]
                                for p1, p2 in al:
                                    if _sri(p1, p2, bpad):
                                        conflict_pair = True
                                        break
                            if not conflict_pair and bl:
                                apad = pads[cid]
                                for p1, p2 in bl:
                                    if _sri(p1, p2, apad):
                                        conflict_pair = True
                                        break
                            if not conflict_pair and al and bl:
                                for a1, a2 in al:
                                    for b1, b2 in bl:
                                        if _si(a1, a2, b1, b2):
                                            conflict_pair = True
                                            break
                                    if conflict_pair:
                                        break
                    if conflict_pair:
                        masks[cid] |= 1 << other
                        masks[other] |= 1 << cid
                active.append(cid)

    best_assignment: dict[str, int] = {}
    best_total = 10 ** 9

    def total(assigned: dict[str, int], mask: int) -> int:
        return sum((masks[cid] & mask).bit_count()
                   for cid in assigned.values()) // 2

    for restart in range(3):
        order = [task.id for task in tasks]
        if restart == 0:
            order.sort(key=lambda label_id: -next(
                task.priority for task in tasks if task.id == label_id))
        else:
            rng.shuffle(order)
        assigned: dict[str, int] = {}
        assigned_mask = 0
        for label_id in order:
            ids = by_label.get(label_id)
            if not ids:
                continue
            best = min(ids, key=lambda cid: ((masks[cid] & assigned_mask).bit_count(),
                                             records[cid].cost))
            assigned[label_id] = best
            assigned_mask |= 1 << best
        for _ in range(iterations):
            counts = {label_id: (masks[cid] & assigned_mask).bit_count()
                      for label_id, cid in assigned.items()}
            current = sum(counts.values()) // 2
            if current == 0:
                return {label_id: records[cid] for label_id, cid in assigned.items()}
            if current < best_total:
                best_total = current
                best_assignment = dict(assigned)
            worst = max(counts, key=lambda key: (counts[key], key))
            others_mask = assigned_mask & ~(1 << assigned[worst])
            best_move: tuple[int, float, int] | None = None
            for cid in by_label.get(worst, []):
                score = (masks[cid] & others_mask).bit_count()
                cost = records[cid].cost
                if best_move is None or score < best_move[0] or \
                        (score == best_move[0] and cost < best_move[1]):
                    best_move = (score, cost, cid)
            if best_move is None:
                break
            assigned[worst] = best_move[2]
            assigned_mask = others_mask | (1 << best_move[2])
        final_total = total(assigned, assigned_mask)
        if final_total < best_total:
            best_total = final_total
            best_assignment = dict(assigned)
    return {label_id: records[cid] for label_id, cid in best_assignment.items()}


def _repair_split_pairs(
        tasks: list[LabelTask], candidates: dict[str, list[LabelCandidate]],
        assignment: dict[str, LabelCandidate], margin: float,
        conflict=None) -> dict[str, LabelCandidate]:
    """Reunite designator/value pairs that landed on opposite symbol faces.

    The exact solver places designators before values and stops at the first
    conflict-free completion, so a value's only local slot can be on the
    opposite side of its resistor even though moving the designator and value
    together to the other face would keep them adjacent.  After assignment,
    try a small same-face pair relocation per split owner while every other
    label stays fixed.  This only accepts a strictly compatible configuration.
    """
    def incompatible(cand: LabelCandidate,
                     others: dict[str, LabelCandidate]) -> bool:
        for other in others.values():
            if conflict is not None:
                if conflict(cand, other):
                    return True
            elif candidates_conflict(cand, other, margin):
                return True
        return False

    def pair_blocked(a: LabelCandidate, b: LabelCandidate) -> bool:
        if conflict is not None:
            return bool(conflict(a, b))
        return candidates_conflict(a, b, margin)

    by_owner: dict[str, dict[str, str]] = {}
    for task in tasks:
        if task.owner and task.kind in ("designator", "value"):
            by_owner.setdefault(task.owner, {})[task.kind] = task.id
    for owner in sorted(by_owner):
        ids = by_owner[owner]
        did = ids.get("designator")
        vid = ids.get("value")
        if not did or not vid:
            continue
        dcur = assignment.get(did)
        vcur = assignment.get(vid)
        if dcur is None or vcur is None or dcur.face == vcur.face:
            continue
        others = {key: val for key, val in assignment.items()
                  if key not in (did, vid)}
        dcands = candidates.get(did, [])
        vcands = candidates.get(vid, [])
        faces = {cand.face for cand in dcands}
        best: tuple[float, LabelCandidate, LabelCandidate] | None = None
        for face in sorted(faces):
            dface = sorted(
                (cand for cand in dcands if cand.face == face),
                key=lambda c: (c.leader is not None, c.cost, c.order))[:24]
            vface = sorted(
                (cand for cand in vcands if cand.face == face),
                key=lambda c: (c.leader is not None, c.cost, c.order))[:24]
            for dc in dface:
                if dc.leader is not None or incompatible(dc, others):
                    continue
                for vc in vface:
                    if vc.leader is not None:
                        continue
                    if pair_blocked(dc, vc) or incompatible(vc, others):
                        continue
                    dx = (dc.rect.x0 + dc.rect.x1) / 2.0 - (vc.rect.x0 + vc.rect.x1) / 2.0
                    dy = (dc.rect.y0 + dc.rect.y1) / 2.0 - (vc.rect.y0 + vc.rect.y1) / 2.0
                    score = dc.cost + vc.cost + 0.55 * (dx * dx + dy * dy) ** 0.5
                    if best is None or score < best[0]:
                        best = (score, dc, vc)
        if best is not None:
            assignment[did] = best[1]
            assignment[vid] = best[2]
    return assignment


def _repair_leader_labels(tasks: list[LabelTask],
                          candidates: dict[str, list[LabelCandidate]],
                          assignment: dict[str, LabelCandidate],
                          margin: float,
                          conflict) -> dict[str, LabelCandidate]:
    """Eliminate leader-line labels when a small local swap can do it.

    The first feasible exact search is fast, but a label that is blocked by
    one already-assigned neighbour can be pushed onto a leader candidate even
    though moving that single neighbour would free a clean face.  Try one-for-
    one relocations, never introducing a new leader and never returning an
    assignment with more leaders than the input.
    """
    task_by_id = {task.id: task for task in tasks}

    def is_clean_move(label_id: str, cand: LabelCandidate,
                      skip: set[str]) -> bool:
        for other_id, other_cand in assignment.items():
            if other_id == label_id or other_id in skip:
                continue
            if conflict(cand, other_cand):
                return False
        return True

    changed = True
    passes = 0
    while changed and passes < 3:
        changed = False
        passes += 1
        for task in tasks:
            current = assignment.get(task.id)
            if current is None or current.leader is None:
                continue
            alternatives = sorted(
                (c for c in candidates.get(task.id, [])
                 if c.leader is None and c is not current),
                key=lambda c: (c.cost, c.order))
            fixed = False
            for alt in alternatives:
                if is_clean_move(task.id, alt, set()):
                    assignment[task.id] = alt
                    changed = fixed = True
                    break
                blockers = [oid for oid, oc in assignment.items()
                            if oid != task.id and conflict(alt, oc)]
                if len(blockers) > 2:
                    continue
                # Prefer relocating a single blocker; keep all other labels
                # untouched.  Both labels end up non-leaders.
                blocker_id = blockers[0] if blockers else ""
                if len(blockers) == 1 and blocker_id in task_by_id:
                    blocker_alt = sorted(
                        (c for c in candidates.get(blocker_id, [])
                         if c.leader is None and c is not assignment[blocker_id]),
                        key=lambda c: (c.cost, c.order))
                    previous = assignment[blocker_id]
                    for b_alt in blocker_alt:
                        if conflict(b_alt, alt):
                            continue
                        if is_clean_move(blocker_id, b_alt,
                                         {task.id}):
                            assignment[blocker_id] = b_alt
                            assignment[task.id] = alt
                            changed = fixed = True
                            break
                    if fixed:
                        break
                    assignment[blocker_id] = previous
            if fixed:
                continue
    return assignment

def _attempt_page(tasks: list[LabelTask], routed: dict, page: dict,
                  obstacles: Obstacles, style: TextStyle, cfg: dict,
                  components_payload: list[dict[str, Any]],
                  symbols_payload: dict[str, dict[str, Any]],
                  ports_payload: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Try all font scales on one page; return the best attempt for this tier."""
    best: dict[str, Any] | None = None
    for scale in tuple(cfg.get("font_scales") or (1.0,)):
        attempt_style = scaled_style(style, float(scale))
        candidates: dict[str, list[LabelCandidate]] = {}
        attempt_tasks: list[LabelTask] = []
        feasible = True
        for task in tasks:
            raw = _candidates_for(task, attempt_style, cfg)
            owner = None if task.kind == "net" else task.owner
            good = _filter_unary(raw, obstacles, owner)
            if not good:
                # Designators are mandatory.  Value/net labels are optional
                # and must never collapse the whole page to solver="none".
                if task.kind == "designator":
                    feasible = False
                    break
                continue
            candidates[task.id] = good
            attempt_tasks.append(task)
        if not feasible:
            continue
        margin = float(cfg.get("label_gap", 0.08))
        pair_cache: dict[tuple[int, int], bool] = {}
        pad_cache: dict[int, Any] = {}
        def pair_conflict(a: LabelCandidate, b: LabelCandidate) -> bool:
            if a.label_id == b.label_id:
                return False
            ia, ib = id(a), id(b)
            key = (ia, ib) if ia <= ib else (ib, ia)
            cached = pair_cache.get(key)
            if cached is None:
                apad = pad_cache.get(ia)
                if apad is None:
                    apad = a.rect.expand(margin)
                    pad_cache[ia] = apad
                bpad = pad_cache.get(ib)
                if bpad is None:
                    bpad = b.rect.expand(margin)
                    pad_cache[ib] = bpad
                cached = candidates_conflict(a, b, margin, apad, bpad)
                pair_cache[key] = cached
            return cached
        # Exact DFS is exponential on dense pages (50-component RC ladder:
        # 97 labels took >100s).  Above the threshold use the deterministic
        # local search directly; it still yields 0-overlap or reports a
        # residual, and keeps the one-command perf budget.
        exact_max = int(cfg.get("exact_max_tasks", 45))
        assignment = None
        steps = 0
        solver_name = "greedy"
        if len(attempt_tasks) <= exact_max:
            assignment, steps = _search(attempt_tasks, candidates, margin,
                                        int(cfg.get("max_steps", 40000)),
                                        conflict=pair_conflict)
            solver_name = "exact"
        if assignment is None and len(attempt_tasks) <= exact_max:
            assignment = _local_search(
                attempt_tasks, candidates, margin,
                iterations=int(cfg.get("local_search_iters", 500)))
            solver_name = "local"
        if assignment is None and len(attempt_tasks) > exact_max:
            # Greedy conflict-free assignment.  Dense 50-component pages have
            # ~100 labels; both exact DFS and the O(n²) local search are far
            # too slow there.  Greedy is O(tasks × candidates × assigned) and
            # is deterministic.
            assigned: dict[str, LabelCandidate] = {}
            for task in sorted(attempt_tasks,
                               key=lambda item: (-int(item.priority), item.id)):
                for cand in candidates.get(task.id) or []:
                    if all(not pair_conflict(cand, other)
                           for other in assigned.values()):
                        assigned[task.id] = cand
                        break
            assignment = assigned
        if assignment is not None:
            # Pair relocation checks every other label, so keep it on the
            # exact-solver-sized pages; dense greedy pages stay O(n) fast.
            if len(attempt_tasks) <= exact_max:
                assignment = _repair_split_pairs(
                    attempt_tasks, candidates, assignment, margin, pair_conflict)
            assignment = _repair_leader_labels(
                attempt_tasks, candidates, assignment,
                margin, pair_conflict)
        probe = _build_labeled(routed, attempt_tasks, assignment, page, {},
                               attempt_style, cfg, components_payload,
                               symbols_payload, ports_payload)
        stats = validate_labeled(probe, attempt_style,
                                 wire_segments_from_routed(routed),
                                 page_rect=obstacles.page_rect,
                                 clearance=float(cfg.get("clearance", 0.045)))
        score = (stats["label_overlap"] * 1000 + stats["label_on_wire"] * 100
                 + stats["out_of_page"])
        attempt = {"score": score, "assignment": assignment, "style": attempt_style,
                   "stats": stats, "steps": steps, "solver": solver_name,
                   "page": dict(page)}
        if best is None or score < best["score"]:
            best = attempt
        if score == 0:
            break
    return best


def _solve_single(design: object, routed: dict, symbols: object,
                  config: dict | None = None) -> dict:
    """Place labels on one page (the historical v2 path).

    Returns a new LabeledIR dictionary; *routed* is never mutated.  If the
    full label set cannot be placed without overlap, optional value labels are
    dropped first (then net labels), keeping the mandatory designators clean.
    """
    cfg = _cfg(config)
    styles = _styles_of(design)
    if not cfg.get("theme"):
        cfg["theme"] = styles.get("theme") or None
    style = resolve_text_style(cfg, styles)
    sheet_id = routed.get("sheet_id")
    sheet = _sheet_of(design, str(sheet_id) if sheet_id else None)
    # Single-page routed input still carries the router's page-local ports
    # (with preferred_x/y + side metadata).  The original DesignIR sheet only
    # has bare {name, net, direction}, so build a page-local sheet view to
    # keep the rendered port slots identical to the router's terminals.
    routed_pages_now = _routed_pages(routed)
    if routed_pages_now and routed_pages_now[0].get("ports"):
        page_view = _page_design(design, dict(routed_pages_now[0]))
        sheets_view = page_view.get("sheets") or []
        if sheets_view:
            sheet = sheets_view[0]
    base_page = resolve_page(routed, sheet, symbols, cfg)
    page_variants: list[dict[str, Any]] = [dict(base_page)]
    if cfg.get("auto_page", True):
        for grow in tuple(cfg.get("page_growth") or ())[1:]:
            grown = dict(base_page)
            grown["w"] = float(base_page["w"]) + float(grow)
            grown["h"] = float(base_page["h"]) + float(grow)
            grown["w_cm"] = float(base_page.get("w_cm", base_page["w"])) + float(grow)
            grown["h_cm"] = float(base_page.get("h_cm", base_page["h"])) + float(grow)
            page_variants.append(grown)

    tasks, _bbox_map = _build_tasks(sheet, routed, symbols, style, cfg)
    components_payload = _components_payload(sheet, routed)
    symbols_payload = _symbols_payload(sheet, symbols)
    ports_payload = _ports_payload(sheet)
    # Page-level decoration inputs (ports, title block, theme) must reach the
    # annotation builder and the content-rect calculation on every variant.
    for variant in page_variants:
        if ports_payload and not variant.get("ports"):
            variant["ports"] = list(ports_payload)
        if styles.get("title_block") and not variant.get("title_block"):
            variant["title_block"] = dict(styles.get("title_block") or {})
        if styles.get("theme") and not variant.get("theme"):
            variant["theme"] = styles.get("theme")
        if not variant.get("sheet"):
            variant["sheet"] = str(routed.get("sheet_id") or "main")
    designators = [task for task in tasks if task.kind == "designator"]
    nets = [task for task in tasks if task.kind == "net"]
    values_by_owner = {task.owner: task for task in tasks if task.kind == "value"}

    best: dict[str, Any] | None = None
    total_steps = 0
    used_tier = "full"
    used_tasks = tasks

    def attempt_tier(tier_name: str, tier_tasks: list[LabelTask]) -> bool:
        nonlocal best, total_steps, used_tier, used_tasks
        for page in page_variants:
            obstacles = _build_obstacles(sheet, routed, symbols, page, style, cfg)
            attempt = _attempt_page(tier_tasks, routed, page, obstacles, style,
                                    cfg, components_payload, symbols_payload,
                                    ports_payload)
            if attempt is None:
                continue
            total_steps += int(attempt["steps"])
            if best is None or attempt["score"] < best["score"]:
                best = attempt
                used_tier = tier_name
                used_tasks = tier_tasks
            if best["score"] == 0:
                return True
        return False

    if attempt_tier("full", tasks):
        pass
    elif len(designators) + len(nets) < len(tasks):
        # Drop only the value labels whose owners are involved in a conflict;
        # keep every value that already sits cleanly.
        conflict_owners: set[str] = set()
        for detail in (best or {}).get("stats", {}).get("details", []):
            if detail.startswith("overlap:"):
                parts = detail.split(":")
                conflict_owners.update(parts[1:3])
        partial_tasks = designators + nets + [
            task for owner, task in sorted(values_by_owner.items())
            if owner not in conflict_owners]
        if len(partial_tasks) < len(tasks):
            if attempt_tier("partial-values", partial_tasks):
                pass
            elif len(designators) + len(nets) < len(partial_tasks):
                attempt_tier("no-values", designators + nets)

    # Last-resort label tier: net labels are optional.  If the full/partial
    # attempts still have overlap/on-wire defects, keep mandatory designators
    # and drop the optional net labels instead of shipping a D3/D4 hard issue.
    if best is not None and best["score"] > 0 and nets:
        attempt_tier("designators-only", designators)

    if best is None:
        best = {"score": 10 ** 9, "assignment": {}, "style": style,
                "stats": {"label_overlap": 0, "label_on_wire": 0,
                          "out_of_page": 0, "details": [], "label_count": 0},
                "steps": 0, "solver": "none", "page": dict(base_page)}
        used_tasks = tasks
    page = best["page"]
    attempt_style = best["style"]
    labeled = _build_labeled(routed, used_tasks, best["assignment"], page, styles,
                             attempt_style, cfg, components_payload,
                             symbols_payload, ports_payload)
    labeled["net_labels"].extend(_rail_pin_net_labels(
        sheet, routed, symbols, labeled["net_labels"],
        str(labeled.get("page_y_axis", "up"))))
    # Publish scaling: a page wider than the 10cm exam limit is uniformly
    # reduced (cell_cm + font_pt together, so every cell-space coordinate and
    # text box stays identical) instead of overflowing D7.  Keep cell_cm >=
    # 0.80 so strokes/text remain in the printable quality band.
    page_w = float(page.get("w", 0.0) or 0.0)
    if page_w > 0 and attempt_style.cell_cm > 0:
        target_cm = 10.0
        if page_w * attempt_style.cell_cm > target_cm + 1e-9:
            scale = max(0.78, target_cm / (page_w * attempt_style.cell_cm))
            scaled_cm = attempt_style.cell_cm * scale
            scaled_pt = attempt_style.size_pt * scale
            labeled["label_style"] = {
                "family": attempt_style.family,
                "size_pt": scaled_pt,
                "cell_cm": scaled_cm,
            }
    # Net electrical class drives the renderer: power/ground nets become
    # supply symbols instead of plain text labels on the rail.
    labeled["net_classes"] = {
        str(attr(net, "name", "")): str(attr(net, "klass", ""))
        for net in _nets(sheet) if str(attr(net, "name", ""))}
    if cfg.get("page_annotations", True):
        labeled["page_annotations"] = build_page_annotations(
            page, attempt_style, cfg,
            index=int(cfg.get("page_index", 1) or 1),
            total=int(cfg.get("page_total", 1) or 1),
            theme=str(cfg.get("theme") or "") or None)
        labeled["page_annotations_page"] = str(page.get("id") or "")
        labeled["page_annotations_index"] = int(cfg.get("page_index", 1) or 1)
        labeled["page_annotations_total"] = int(cfg.get("page_total", 1) or 1)
    obstacles = _build_obstacles(sheet, routed, symbols, page, style, cfg)
    stats = validate_labeled(labeled, attempt_style,
                             wire_segments_from_routed(routed),
                             page_rect=obstacles.page_rect,
                             clearance=float(cfg.get("clearance", 0.045)))
    warnings: list[str] = []
    if stats["label_overlap"] or stats["label_on_wire"] or stats["out_of_page"]:
        warnings.append("label placement residual: overlap=%d on_wire=%d out_of_page=%d"
                        % (stats["label_overlap"], stats["label_on_wire"],
                           stats["out_of_page"]))
    if used_tier != "full":
        warnings.append("label fallback: %s" % used_tier)
    missing_values = sum(1 for task in tasks if task.kind == "value") -         sum(1 for task in used_tasks if task.kind == "value")
    if missing_values:
        warnings.append("value labels omitted: %d" % missing_values)
    leader_count = sum(1 for item in labeled["labels"] if item.get("leader"))
    labeled["label_stats"] = {
        "labels": len(labeled["labels"]),
        "net_labels": len(labeled["net_labels"]),
        "leader": leader_count,
        "overlap": stats["label_overlap"],
        "on_wire": stats["label_on_wire"],
        "out_of_page": stats["out_of_page"],
        "font_size_pt": float((labeled.get("label_style") or {}).get("size_pt", attempt_style.size_pt)),
        "font_scale": (float((labeled.get("label_style") or {}).get("size_pt", attempt_style.size_pt)) / style.size_pt) if style.size_pt else 1.0,
        "search_steps": total_steps,
        "solver": best["solver"],
        "tier": used_tier,
        "warnings": warnings,
    }
    return labeled


# ---------------------------------------------------------------------------
# PageIR-aware label solving (v3 contract §3)
# ---------------------------------------------------------------------------
def _page_mapping(page: object) -> dict[str, Any]:
    """Normalise a PageIR dict / dataclass into a plain mapping."""
    if isinstance(page, dict):
        return dict(page)
    as_dict = getattr(page, "as_dict", None)
    if callable(as_dict):
        return dict(as_dict())
    keys = ("id", "sheet", "w", "h", "margin", "frame", "title_block",
            "number", "total", "poses", "wires", "junctions", "labels",
            "net_labels", "ports", "refs", "opens", "page_y_axis")
    return {key: getattr(page, key) for key in keys if hasattr(page, key)}


def _routed_pages(routed: dict) -> list[dict[str, Any]]:
    """Return the PageIR list carried by a routed/placement dict."""
    raw = routed.get("pages") if isinstance(routed, dict) else None
    if not isinstance(raw, (list, tuple)) or not raw:
        return []
    return [_page_mapping(page) for page in raw]


def _page_design(design: object, page: dict[str, Any]) -> dict[str, Any]:
    """A one-sheet DesignIR view containing only the components of *page*."""
    sheet_id = str(page.get("sheet") or "main")
    source = _sheet_of(design, sheet_id)
    refs = {str(ref) for ref in (page.get("refs") or [])}
    if not refs:
        refs = {str(ref) for ref in (page.get("poses") or {})}
    components = [comp for comp in _components(source)
                  if not refs or str(attr(comp, "ref", "")) in refs]
    page_sheet = {
        "id": sheet_id,
        "components": components,
        "nets": list(_nets(source)),
        "ports": list(page.get("ports") or []),
    }
    return {"version": 3, "sheets": [page_sheet],
            "styles": _styles_of(design)}


def _page_routed(page: dict[str, Any]) -> dict[str, Any]:
    """One PageIR page as a page-local RoutedIR input for the label solver."""
    page_id = str(page.get("id") or page.get("page_id") or "main")
    width = float(page.get("w", 0.0) or 0.0)
    height = float(page.get("h", 0.0) or 0.0)
    margin = float(page.get("margin", 0.30) or 0.30)
    return {
        "sheet_id": str(page.get("sheet") or "main"),
        "poses": dict(page.get("poses") or {}),
        "wires": list(page.get("wires") or []),
        "junctions": list(page.get("junctions") or []),
        "opens": list(page.get("opens") or []),
        "sheet_sizes": {page_id: {"w": width, "h": height,
                                  "margin": margin}},
    }


def _page_label_config(config: dict | None, page: dict[str, Any],
                       index: int, total: int) -> dict[str, Any]:
    cfg = dict(config or {})
    cfg["page"] = dict(page)
    cfg["auto_page"] = False
    cfg["page_index"] = int(page.get("number") or page.get("index") or index + 1)
    cfg["page_total"] = int(page.get("total") or total)
    cfg["page_y_axis"] = str(page.get("page_y_axis") or cfg.get("page_y_axis", "up"))
    return cfg


def solve_pages(design: object, routed: dict, symbols: object,
                config: dict | None = None) -> dict:
    """Solve labels independently on every PageIR page and merge the result.

    Each page is solved in its own coordinate space with that page's poses,
    wires, junctions and ports; every label/net label carries ``page=<id>``.
    The returned LabeledIR keeps the single-page shape at the top level (all
    labels concatenated) and adds ``pages[i].labels/net_labels`` per page.
    """
    pages = _routed_pages(routed)
    if not pages:
        return _solve_single(design, routed, symbols, config)
    page_labels: list[dict[str, Any]] = []
    page_entries: list[dict[str, Any]] = []
    for index, page in enumerate(pages):
        page = dict(page)
        page_id = str(page.get("id") or page.get("page_id") or "main:p%d" % (index + 1))
        page["id"] = page_id
        page["total"] = int(page.get("total") or len(pages))
        page["number"] = int(page.get("number") or page.get("index") or index + 1)
        page_design = _page_design(design, page)
        page_routed = _page_routed(page)
        page_config = _page_label_config(config, page, index, len(pages))
        labeled = _solve_single(page_design, page_routed, symbols, page_config)
        for item in labeled.get("labels", []):
            item["page"] = page_id
        for item in labeled.get("net_labels", []):
            item["page"] = page_id
        for port in labeled.get("ports", []):
            if isinstance(port, dict) and not port.get("page"):
                port["page"] = page_id
        labeled["page_id"] = page_id
        labeled["sheet_id"] = str(page.get("sheet") or "main")
        page_labels.append(labeled)
        entry = dict(page)
        entry["page_id"] = page_id
        for key in ("components", "symbols", "wires", "junctions", "opens",
                    "labels", "net_labels", "ports", "page_annotations",
                    "page_annotations_page", "page_annotations_index",
                    "page_annotations_total", "page_y_axis", "label_style",
                    "label_stats", "net_classes"):
            if key in labeled:
                entry[key] = labeled[key]
        page_entries.append(entry)

    first = page_labels[0]
    result: dict[str, Any] = dict(first)
    result["sheet_id"] = str(first.get("sheet_id") or routed.get("sheet_id") or "main")
    result["page"] = dict(page_entries[0])
    result["pages"] = page_entries
    for key in ("components", "wires", "junctions", "opens",
                "labels", "net_labels", "ports"):
        merged: list[Any] = []
        for labeled in page_labels:
            merged.extend(labeled.get(key) or [])
        result[key] = merged
    result["symbols"] = {}
    for labeled in page_labels:
        result["symbols"].update(dict(labeled.get("symbols") or {}))
    result.pop("page_annotations", None)
    result.pop("page_annotations_page", None)
    result.pop("page_annotations_index", None)
    result.pop("page_annotations_total", None)
    stats_keys = ("labels", "net_labels", "leader", "overlap", "on_wire",
                  "out_of_page", "search_steps")
    agg: dict[str, Any] = {}
    for key in stats_keys:
        agg[key] = sum(int((labeled.get("label_stats") or {}).get(key, 0))
                       for labeled in page_labels)
    agg["font_size_pt"] = first.get("label_stats", {}).get("font_size_pt", 10.0)
    agg["font_scale"] = first.get("label_stats", {}).get("font_scale", 1.0)
    agg["solver"] = "multi-page"
    agg["tier"] = "full"
    agg["pages"] = len(page_labels)
    agg["warnings"] = [str(w) for labeled in page_labels
                       for w in ((labeled.get("label_stats") or {}).get("warnings") or [])]
    result["label_stats"] = agg
    return result


def solve(design: object, routed: dict, symbols: object,
          config: dict | None = None) -> dict:
    """Label a single page, or every page when *routed* carries a PageIR list."""
    if len(_routed_pages(routed)) > 1:
        return solve_pages(design, routed, symbols, config)
    return _solve_single(design, routed, symbols, config)


def _build_labeled(routed: dict, tasks: list[LabelTask],
                   assignment: dict[str, LabelCandidate], page: dict,
                   styles: dict, style: TextStyle, config: dict,
                   components: list[dict[str, Any]] | None = None,
                   symbols: dict[str, dict[str, Any]] | None = None,
                   ports: list[dict[str, Any]] | None = None) -> dict:
    labeled = copy.deepcopy(routed)
    labels: list[dict[str, Any]] = []
    net_labels: list[dict[str, Any]] = []
    for task in tasks:
        cand = assignment.get(task.id)
        if cand is None:
            continue
        if task.kind == "net":
            net_labels.append({"net": task.id.split(":", 1)[1],
                               "text": cand.text, "x": round(cand.x, 6),
                               "y": round(cand.y, 6)})
        else:
            labels.append({"owner": task.owner, "kind": task.kind,
                           "text": cand.text, "x": round(cand.x, 6),
                           "y": round(cand.y, 6), "anchor": cand.anchor,
                           "leader": ([[round(x, 6), round(y, 6)] for x, y in cand.leader]
                                      if cand.leader else None)})
    labeled["labels"] = labels
    labeled["net_labels"] = net_labels
    labeled["page"] = dict(page)
    labeled["page_y_axis"] = str(config.get("page_y_axis", "up"))
    labeled["styles"] = dict(styles)
    labeled["components"] = list(components or [])
    labeled["symbols"] = dict(symbols or {})
    labeled["ports"] = list(ports or [])
    labeled["label_style"] = {"family": style.family, "size_pt": style.size_pt,
                              "cell_cm": style.cell_cm}
    return labeled


def validate(labeled: dict, config: dict | None = None) -> dict:
    """Re-check a LabeledIR with the same metrics used by the solver."""
    pages = labeled.get("pages") if isinstance(labeled, dict) else None
    if isinstance(pages, list) and len(pages) > 1:
        aggregate: dict[str, Any] = {
            "label_overlap": 0, "label_on_wire": 0, "out_of_page": 0,
            "details": [], "label_count": 0, "pages": len(pages),
        }
        for page in pages:
            view = dict(labeled)
            view.update(page)
            view["page"] = dict(page)
            view.pop("pages", None)
            result = validate(view, config)
            for key in ("label_overlap", "label_on_wire", "out_of_page",
                        "label_count"):
                aggregate[key] += int(result.get(key, 0) or 0)
            aggregate["details"].extend("%s: %s" % (page.get("id", ""), detail)
                                        for detail in (result.get("details") or []))
        return aggregate
    cfg = _cfg(config)
    style_info = dict(labeled.get("label_style") or {})
    style = TextStyle(family=str(style_info.get("family", "serif")),
                      size_pt=float(style_info.get("size_pt", 10.0)),
                      cell_cm=float(style_info.get("cell_cm", 1.0)))
    page = _page_from_mapping(labeled.get("page"))
    page_rect = None
    if page is not None:
        styles = dict(labeled.get("styles") or {})
        theme = str(page.get("frame") or styles.get("theme") or "").strip().lower() or None
        page_rect = content_rect(page, style, theme=theme)
    return validate_labeled(labeled, style,
                            wire_segments_from_routed(labeled),
                            page_rect=page_rect,
                            clearance=float(cfg.get("clearance", 0.045)))


__all__ = ["DEFAULT_CONFIG", "solve", "solve_pages", "validate", "resolve_page"]
