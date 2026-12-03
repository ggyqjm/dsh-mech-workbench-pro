#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Global label solver for schematic v2 (contract §4).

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
import random
from typing import Any, Iterable

from ..geometry import Point, Rect
from .candidates import (build_component_candidates, build_net_candidates,
                         face_order_for)
from .conflicts import (Obstacles, candidate_conflicts, candidates_conflict,
                        junction_points, validate_labeled, wire_segments_from_routed)
from .metrics import TextStyle, resolve_text_style, scaled_style
from .model import LabelCandidate, LabelTask
from .transform import attr, pose_dict, world_bbox, world_ink_bbox

DEFAULT_CONFIG: dict[str, Any] = {
    "font_size_pt": None,
    "font_family": None,
    "cell_cm": None,
    "face_gap": 0.22,
    "wire_label_gap": 0.18,
    "label_gap": 0.08,
    "clearance": 0.045,
    "page_margin": 0.30,
    "page_y_axis": "up",
    "font_scales": (1.0, 0.92, 0.84, 0.76),
    "max_steps": 40000,
    "local_search_iters": 500,
    "page": None,
    "auto_page": True,
    "page_growth": (0.0, 2.0),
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
        return dict(design.get("styles") or {})
    return dict(getattr(design, "styles", {}) or {})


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
        return {"w": float(raw["w"]), "h": float(raw["h"]),
                "unit": str(raw.get("unit", "cell")),
                "margin": float(raw.get("margin", 0.30))}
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
        spec = _get_symbol(symbols, str(attr(comp, "kind", "")))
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
            page["margin"] = float(cfg.get("page_margin", 0.30))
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
        spec = _get_symbol(symbols, kind)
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
            text = port_by_net[name]
        elif klass in ("power", "ground"):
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
    return [{"name": str(attr(port, "name", "")),
             "net": str(attr(port, "net", "")),
             "direction": str(attr(port, "direction", "passive"))}
            for port in _ports(sheet)]


def _build_obstacles(sheet: object, routed: dict, symbols: object,
                     page: dict, style: TextStyle, config: dict) -> Obstacles:
    cfg = _cfg(config)
    page_y_axis = str(cfg.get("page_y_axis", "up"))
    poses = routed.get("poses") or {}
    symbol_rects: list[tuple[str, Rect]] = []
    for comp in _components(sheet):
        ref = str(attr(comp, "ref", ""))
        spec = _get_symbol(symbols, str(attr(comp, "kind", "")))
        if spec is None:
            continue
        pose = poses.get(ref) if isinstance(poses, dict) else None
        if pose is None:
            pose = attr(comp, "pose", None)
        symbol_rects.append((ref, world_ink_bbox(spec, pose, page_y_axis)))
    margin = float(page.get("margin", cfg.get("page_margin", 0.30)))
    page_rect = Rect(margin, margin, float(page["w"]) - margin, float(page["h"]) - margin)
    return Obstacles(symbol_rects=symbol_rects,
                     wire_segments=wire_segments_from_routed(routed),
                     junctions=junction_points(routed),
                     page_rect=page_rect,
                     clearance=float(cfg.get("clearance", 0.045)))


def _candidates_for(task: LabelTask, style: TextStyle, config: dict) -> list[LabelCandidate]:
    if task.kind == "net":
        return build_net_candidates(task, style, config)
    return build_component_candidates(task, style, config)


def _filter_unary(candidates: list[LabelCandidate], obstacles: Obstacles,
                  owner: str | None) -> list[LabelCandidate]:
    good: list[LabelCandidate] = []
    for cand in candidates:
        if not candidate_conflicts(cand, obstacles, owner):
            good.append(cand)
    return good


# ---------------------------------------------------------------------------
# Exact search
# ---------------------------------------------------------------------------
def _compatible(cand: LabelCandidate, assigned: dict[str, LabelCandidate],
                margin: float) -> bool:
    return all(not candidates_conflict(cand, other, margin)
               for other in assigned.values())


def _search(tasks: list[LabelTask], candidates: dict[str, list[LabelCandidate]],
            margin: float, max_steps: int) -> tuple[dict[str, LabelCandidate] | None, int]:
    """Chronological backtracking with MRV ordering (candidate count)."""
    order = sorted(tasks, key=lambda t: (len(candidates.get(t.id, [])), -t.priority, t.id))
    assigned: dict[str, LabelCandidate] = {}
    steps = 0

    def rec(pos: int) -> bool:
        nonlocal steps
        if pos >= len(order):
            return True
        task = order[pos]
        for cand in sorted(candidates.get(task.id, []), key=lambda c: (c.cost, c.order)):
            steps += 1
            if steps > max_steps:
                return False
            if not _compatible(cand, assigned, margin):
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
                    margin: float) -> int:
    return sum(1 for other in assigned.values()
               if other.label_id != cand.label_id
               and candidates_conflict(cand, other, margin))


def _local_search(tasks: list[LabelTask], candidates: dict[str, list[LabelCandidate]],
                  margin: float, seed: int = 42,
                  iterations: int = 8000) -> dict[str, LabelCandidate]:
    """Deterministic min-conflicts repair with several restarts."""
    rng = random.Random(seed)
    best_assignment: dict[str, LabelCandidate] = {}
    best_total = 10 ** 9

    def total(assignment: dict[str, LabelCandidate]) -> int:
        count = 0
        values = list(assignment.values())
        for i in range(len(values)):
            for j in range(i + 1, len(values)):
                if values[i].label_id != values[j].label_id and                         candidates_conflict(values[i], values[j], margin):
                    count += 1
        return count

    for restart in range(3):
        order = [task.id for task in tasks]
        if restart == 0:
            order.sort(key=lambda label_id: -next(
                task.priority for task in tasks if task.id == label_id))
        else:
            rng.shuffle(order)
        assigned: dict[str, LabelCandidate] = {}
        for label_id in order:
            cands = candidates.get(label_id, [])
            if not cands:
                continue
            best = min(cands, key=lambda c: (_conflict_count(c, assigned, margin), c.cost))
            assigned[label_id] = best
        for _ in range(iterations):
            current = total(assigned)
            if current == 0:
                return assigned
            if current < best_total:
                best_total = current
                best_assignment = dict(assigned)
            counts = {label_id: _conflict_count(cand, assigned, margin)
                      for label_id, cand in assigned.items()}
            worst = max(counts, key=lambda k: (counts[k], k))
            others = {k: v for k, v in assigned.items() if k != worst}
            best_move: tuple[int, float, LabelCandidate] | None = None
            for cand in candidates.get(worst, []):
                score = _conflict_count(cand, others, margin)
                if best_move is None or score < best_move[0] or                         (score == best_move[0] and cand.cost < best_move[1]):
                    best_move = (score, cand.cost, cand)
            if best_move is None:
                break
            assigned[worst] = best_move[2]
        if total(assigned) < best_total:
            best_total = total(assigned)
            best_assignment = dict(assigned)
    return best_assignment or assigned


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
        feasible = True
        for task in tasks:
            raw = _candidates_for(task, attempt_style, cfg)
            owner = None if task.kind == "net" else task.owner
            good = _filter_unary(raw, obstacles, owner)
            if not good:
                feasible = False
                break
            candidates[task.id] = good
        if not feasible:
            continue
        margin = float(cfg.get("label_gap", 0.08))
        assignment, steps = _search(tasks, candidates, margin,
                                    int(cfg.get("max_steps", 40000)))
        solver_name = "exact"
        if assignment is None:
            assignment = _local_search(tasks, candidates, margin,
                                       iterations=int(cfg.get("local_search_iters", 500)))
            solver_name = "local"
        probe = _build_labeled(routed, tasks, assignment, page, {},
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


def solve(design: object, routed: dict, symbols: object,
          config: dict | None = None) -> dict:
    """Place every component designator/value and requested net label.

    Returns a new LabeledIR dictionary; *routed* is never mutated.  If the
    full label set cannot be placed without overlap, optional value labels are
    dropped first (then net labels), keeping the mandatory designators clean.
    """
    cfg = _cfg(config)
    styles = _styles_of(design)
    style = resolve_text_style(cfg, styles)
    sheet_id = routed.get("sheet_id")
    sheet = _sheet_of(design, str(sheet_id) if sheet_id else None)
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
        "font_size_pt": attempt_style.size_pt,
        "font_scale": (attempt_style.size_pt / style.size_pt) if style.size_pt else 1.0,
        "search_steps": total_steps,
        "solver": best["solver"],
        "tier": used_tier,
        "warnings": warnings,
    }
    return labeled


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
    cfg = _cfg(config)
    style_info = dict(labeled.get("label_style") or {})
    style = TextStyle(family=str(style_info.get("family", "serif")),
                      size_pt=float(style_info.get("size_pt", 10.0)),
                      cell_cm=float(style_info.get("cell_cm", 1.0)))
    page = _page_from_mapping(labeled.get("page"))
    page_rect = None
    if page is not None:
        margin = float(page.get("margin", cfg.get("page_margin", 0.30)))
        page_rect = Rect(margin, margin, page["w"] - margin, page["h"] - margin)
    return validate_labeled(labeled, style,
                            wire_segments_from_routed(labeled),
                            page_rect=page_rect,
                            clearance=float(cfg.get("clearance", 0.045)))


__all__ = ["DEFAULT_CONFIG", "solve", "validate", "resolve_page"]
