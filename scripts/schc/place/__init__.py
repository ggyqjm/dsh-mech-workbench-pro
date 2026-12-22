#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 布局引擎（place）公共入口。

    place.solve(design, symbols, config) -> Placement
    place.solve_pages(design, symbols, config) -> {"pages": [PageIR, ...], ...}

Placement（v2 契约 §4，附加键为向后兼容的诊断/下游提示）：

    {
      "poses": {"R1": {"x": 1.0, "y": 2.0, "rot": 0, "mirror": 0}, ...},
      "sheet_sizes": {"main": {"w": 10.0, "h": 14.0}, ...},
      "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0},
      "page_of": {"R1": "main"},
      "pages": [{"id": "main", "sheet": "main", "refs": [...],
                 "w": 10.0, "h": 14.0, "poses": {...},   # v3：每页独立坐标
                 "bands": {...}, "blocks": [...],
                 "margin": 0.5, "frame": "box", "title_block": {},
                 "page_group": "p1", "constraint_report": [...]}],
      "blocks": [...],
      "bands": {...},
      "diagnostics": {"overlaps": [], "out_of_bounds": [], "warnings": [],
                      "page_overflow": [], "constraint_violations": [],
                      "constraints": [...], "ok": True}
    }

v3 行为：
  * ``Sheet.constraints`` 的 place 约束（align/symmetry/keepout/proximity/page）
    是**硬约束**：先投影/修复（constraints.enforce），再在页内做模拟退火 +
    贪心局部搜索（anneal.optimise）；无法满足时抛可读的 ``EmbedError``。
  * **每页独立**：分页后每页各自排布、各自平移，``pages[i]["poses"]`` 是相对
    该页左下角的坐标；多页时 ``sheet_sizes`` / ``page_of`` 键是 ``"<sheet>:p<n>"``。
  * ``Sheet.page`` / ``config.page_spec`` 给出固定页尺寸时按固定页排。

坐标单位是格。本模块只依赖 schc.ir / schc.geometry 与 place 子包，不 import
render/route。输入对象只读：solve 返回全新 dict，绝不回写 DesignIR。
"""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..geometry import Rect
from ..ir import Design
from .anneal import optimise
from .blocks import recognize
from .config import normalize_config
from .constraints import (EmbedError, PlaceConstraint, constraint_report,
                          evaluate, extract_place_constraints, page_groups,
                          shifted_constraints, validate_constraints)
from .cost import page_cost, score
from .flow import analyse_flow
from .graph import build_graph
from .legalize import (check_layout, content_bbox, resolve_overlaps,
                       snap_blocks)
from .paginate import (PagePlan, content_box, page_geometry, plan_pages,
                       sheet_page_spec)
from .solver import arrange
from .templates import compose

__all__ = ["solve", "solve_pages", "normalize_config", "EmbedError"]


def _translate(poses: Mapping[str, Mapping[str, Any]], dx: float,
               dy: float) -> dict[str, dict[str, Any]]:
    return {ref: {"x": round(float(pose["x"]) + dx, 6),
                  "y": round(float(pose["y"]) + dy, 6),
                  "rot": int(pose["rot"]), "mirror": int(pose["mirror"])}
            for ref, pose in sorted(poses.items())}


def _translate_bounds(bounds: Rect, dx: float, dy: float) -> Rect:
    return Rect(bounds.x0 - dx, bounds.y0 - dy, bounds.x1 - dx, bounds.y1 - dy)


def _page_anchors(anchors: Mapping[str, float],
                  constraints: Sequence[PlaceConstraint],
                  dx: float, dy: float) -> dict[str, float]:
    """把局部坐标里的对称轴平移到页坐标。"""
    out = dict(anchors)
    for constraint in constraints:
        if constraint.type != "symmetry":
            continue
        key = "sym:%d" % constraint.index
        if key in out:
            out[key] = round(float(out[key]) + (dx if constraint.axis == "x" else dy), 6)
    return out


def _constraints_for_page(constraints: Sequence[PlaceConstraint],
                          refs: Sequence[str], page_token: str
                          ) -> list[PlaceConstraint]:
    """过滤出该页的几何约束；跨页约束直接报错（硬约束不许静默忽略）。"""
    ref_set = set(refs)
    out: list[PlaceConstraint] = []
    for constraint in constraints:
        if constraint.type == "page":
            continue
        if constraint.type == "keepout":
            scope = constraint.page_scope
            if scope is not None and page_token:
                # 允许 keepout 用 page 值限定作用页
                from .constraints import normalize_page_token
                if normalize_page_token(scope) != page_token:
                    continue
            out.append(constraint)
            continue
        if not set(constraint.refs) <= ref_set:
            raise EmbedError(
                "constraint %r spans components on multiple pages (%s); "
                "align/symmetry/proximity must stay within one page"
                % (constraint.as_dict(), ", ".join(sorted(constraint.refs))))
        out.append(constraint)
    return out


def _fit_page(plan: PagePlan, poses: Mapping[str, Mapping[str, Any]],
              graph: Any, cfg: Mapping[str, Any],
              constraints: Sequence[PlaceConstraint]
              ) -> tuple[dict[str, dict[str, Any]], dict[str, Any],
                         dict[str, float], list[dict[str, Any]]]:
    """页内合法化：约束投影/修复 → 退火局部搜索 → 平移进页。"""
    current = {ref: dict(pose) for ref, pose in poses.items()}
    anchors: dict[str, float] = {}
    fixed_page = plan.page_spec is not None
    geo = page_geometry(plan, current, graph, cfg, plan.page_spec)
    if constraints:
        # 迭代：约束修复可能改变内容 bbox → 页面平移量变化 → keepout 局部坐标变化。
        # 固定页（PageSpec/keepout 兜底）的页面原点不能跟着内容漂移，否则刚性
        # 平移会被页面平移抵消，约束永远无法判定。
        for _round in range(1 if fixed_page else 8):
            local_constraints = shifted_constraints(constraints, geo["dx"], geo["dy"])
            current, anchors = _enforce_round(current, graph, local_constraints,
                                              cfg, geo, fixed_page=fixed_page)
            if fixed_page:
                break
            new_geo = page_geometry(plan, current, graph, cfg, plan.page_spec)
            if (abs(new_geo["dx"] - geo["dx"]) < 1e-9
                    and abs(new_geo["dy"] - geo["dy"]) < 1e-9):
                geo = new_geo
                break
            geo = new_geo

    if int(cfg.get("anneal_steps", 0) or 0) > 0 or int(cfg.get("local_search_passes", 0) or 0) > 0:
        search_cfg: Mapping[str, Any] = cfg
        if any(block.info.get("segmented") for block in plan.blocks):
            # 链被切段分页时保持从左到右/从上到下的阅读顺序，不做退火挪块。
            search_cfg = dict(cfg)
            search_cfg["anneal_steps"] = 0
            search_cfg["local_search_passes"] = 0
        before_poses = {ref: dict(pose) for ref, pose in current.items()}
        before_anchors = dict(anchors)
        before_geo = dict(geo)
        local_constraints = shifted_constraints(constraints, geo["dx"], geo["dy"])
        block_of = {ref: block.bid for block in plan.blocks for ref in block.refs}
        result = optimise(current, graph, local_constraints, search_cfg,
                          bounds=_translate_bounds(geo["bounds"], geo["dx"], geo["dy"]),
                          block_of=block_of, anchors=anchors)
        current = result["poses"]
        anchors = result["anchors"]
        # 退火可能改变内容 bbox：自动页重算页面几何并再次满足 keepout；
        # 固定页保持页面原点不动（否则位移会被抵消）。
        if not fixed_page:
            for _round in range(8):
                new_geo = page_geometry(plan, current, graph, cfg, plan.page_spec)
                if (abs(new_geo["dx"] - geo["dx"]) < 1e-9
                        and abs(new_geo["dy"] - geo["dy"]) < 1e-9):
                    geo = new_geo
                    break
                geo = new_geo
                if constraints:
                    local_constraints = shifted_constraints(constraints, geo["dx"], geo["dy"])
                    current, anchors = _enforce_round(
                        current, graph, local_constraints, cfg, geo,
                        fixed_page=plan.page_spec is not None)
            # 退火不得把本来能放进标准页的图撑出页容量：超页则回退。
            if geo.get("overflow") and not before_geo.get("overflow"):
                current = before_poses
                anchors = before_anchors
                geo = before_geo

    page_poses = _translate(current, geo["dx"], geo["dy"])
    page_anchors = _page_anchors(anchors, constraints, geo["dx"], geo["dy"])
    report = evaluate(page_poses, graph, constraints, cfg, geo["bounds"],
                      page_anchors)
    if constraints and not report["ok"]:
        from .constraints import violation_messages
        raise EmbedError("page %s: place constraints cannot be satisfied after "
                         "annealing: %s" % (plan.page_id,
                                            "; ".join(violation_messages(report))))
    rows = constraint_report(page_poses, graph, constraints, cfg, page_anchors)
    return page_poses, geo, dict(page_anchors), rows


def _enforce_round(current: dict[str, dict[str, Any]], graph: Any,
                   constraints: Sequence[PlaceConstraint],
                   cfg: Mapping[str, Any], geo: dict[str, Any],
                   fixed_page: bool = False
                   ) -> tuple[dict[str, dict[str, Any]], dict[str, float]]:
    from .constraints import enforce
    local_bounds = (_translate_bounds(geo["bounds"], geo["dx"], geo["dy"])
                    if fixed_page else None)
    return enforce(current, graph, constraints, cfg, bounds=local_bounds)


def _place_page(plan: PagePlan, layouts: Mapping[str, Any], graph: Any,
                flow: Any, cfg: Mapping[str, Any],
                constraints: Sequence[PlaceConstraint]) -> dict[str, Any]:
    """单页：候选排布 → 合法化 → 约束 → 搜索 → 评级；返回最优解。"""
    box = content_box(cfg)
    variants = max(1, int(cfg["variants"]))
    best: dict[str, Any] | None = None
    for variant in range(variants):
        arr = arrange(plan.blocks, layouts, graph, flow, cfg,
                      width_limit=box.width, variant=variant)
        if not arr.poses:
            geo = page_geometry(plan, {}, graph, cfg, plan.page_spec)
            result = {"poses": {}, "geo": geo,
                      "check": check_layout({}, graph),
                      "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0},
                      "variant": variant, "score": 0.0,
                      "constraint_report": [], "anchors": {}}
            if best is None:
                best = result
            continue
        poses = dict(arr.poses)
        block_of = {ref: block.bid for block in plan.blocks for ref in block.refs}
        snap_blocks(poses, graph, cfg, block_of)
        resolve_overlaps(poses, graph, cfg, block_of)
        page_poses, geo, _anchors, rows = _fit_page(
            plan, poses, graph, cfg, constraints)
        check = check_layout(page_poses, graph, geo["bounds"],
                             str(cfg["mirror_axis"]))
        page_cost_value = page_cost(page_poses, graph, cfg)
        page_cost_value["area"] = round(float(geo["w"]) * float(geo["h"]), 6)
        page_score = score(page_cost_value, cfg)
        if best is None or (page_score, variant) < (best["score"], best["variant"]):
            best = {"poses": page_poses, "geo": geo, "check": check,
                    "cost": page_cost_value, "variant": variant,
                    "score": page_score, "constraint_report": rows,
                    "anchors": _anchors}
    assert best is not None
    return best


def _design_components(design: Design) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for sheet in design.sheets:
        for component in sheet.components:
            out[component.ref] = component
    return out


def solve(design: Design, symbols: Mapping[str, Any] | None = None,
          config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """把 DesignIR 排成 Placement（纯函数、确定性、无外部依赖）。"""
    if not isinstance(design, Design):
        raise TypeError("place.solve expects schc.ir.Design, got %r"
                        % (type(design).__name__,))
    base_cfg = normalize_config(config)
    cfg = dict(base_cfg)
    registry = dict(symbols or {})
    poses: dict[str, dict[str, Any]] = {}
    sheet_sizes: dict[str, dict[str, float]] = {}
    page_of: dict[str, str] = {}
    bands: dict[str, dict[str, float]] = {}
    pages: list[dict[str, Any]] = []
    blocks_out: list[dict[str, Any]] = []
    diagnostics: dict[str, Any] = {"overlaps": [], "out_of_bounds": [],
                                   "warnings": [], "page_overflow": [],
                                   "derived_shapes": [], "constraint_violations": [],
                                   "constraints": [], "ok": True}
    total = {"wirelength": 0.0, "crossings": 0, "area": 0.0}
    page_ordinal = 0

    for sheet in design.sheets:
        # Sheets carrying I/O ports get an inner corridor between the frame
        # border and component bodies so port arrows and their inward leads
        # never collide with edge components (e.g. A01's Vin, D17's G3).
        cfg = dict(base_cfg)
        if getattr(sheet, "ports", None):
            # Reserve an inner corridor between component bodies and the frame
            # for outward pin escapes and page-port leads; without it ports
            # lose their routing lane and nets are left open.
            try:
                cfg["edge_clearance"] = max(
                    float(cfg.get("edge_clearance", 0.0) or 0.0), 1.40)
            except (TypeError, ValueError):
                cfg["edge_clearance"] = 1.40
        graph = build_graph(sheet, registry, cfg)
        diagnostics["warnings"].extend(graph.warnings)
        raw_constraints = getattr(sheet, "constraints", None)
        place_constraints = extract_place_constraints(raw_constraints,
                                                      where="sheet %s" % sheet.id)
        validate_constraints(place_constraints,
                             [component.ref for component in sheet.components],
                             where="sheet %s" % sheet.id)
        page_spec = sheet_page_spec(sheet, cfg)
        # keepout 是最终页坐标的硬约束：没有显式 PageSpec 时用固定页框，
        # 否则“画布随内容收缩”会让纵向推移被页面平移抵消，约束不可判定。
        if page_spec is None and any(constraint.type == "keepout"
                                     for constraint in place_constraints):
            page_spec = {"w": float(cfg["page"]["w"]),
                         "h": float(cfg["page"]["h"]),
                         "margin": float(cfg["margin"]),
                         "frame": "box", "title_block": {}}
        flow = analyse_flow(graph, cfg)
        block_list = recognize(graph, flow, cfg)
        layouts = {block.bid: compose(block, graph, cfg) for block in block_list}
        plans = plan_pages(block_list, layouts, graph, flow, cfg, sheet.id,
                           constraints=place_constraints, page_spec=page_spec)
        for plan in plans:
            for block in plan.blocks:
                if block.bid not in layouts:
                    layouts[block.bid] = compose(block, graph, cfg)
        for plan in plans:
            page_ordinal += 1
            refs_on_page = sorted(ref for block in plan.blocks for ref in block.refs)
            page_constraints = _constraints_for_page(place_constraints,
                                                     refs_on_page, plan.page_token)
            best = _place_page(plan, layouts, graph, flow, cfg, page_constraints)
            geo = best["geo"]
            page_poses = best["poses"]
            moved_blocks = []
            for block in plan.blocks:
                if not block.refs:
                    continue
                block_box = content_bbox(
                    {ref: page_poses[ref] for ref in block.refs}, graph,
                    str(cfg["mirror_axis"]))
                moved_blocks.append(block.bid)
                blocks_out.append({
                    "id": block.bid, "kind": block.kind, "page": plan.page_id,
                    "refs": sorted(block.refs), "rank": int(block.rank),
                    "rect": [round(block_box.x0, 6), round(block_box.y0, 6),
                             round(block_box.x1, 6), round(block_box.y1, 6)],
                })
            for ref, pose in page_poses.items():
                if ref in poses:
                    raise ValueError(
                        "place.solve: component ref %r appears on more than one "
                        "sheet/page; Placement.poses is keyed by ref, so refs must "
                        "be globally unique across DesignIR.sheets" % (ref,))
                poses[ref] = pose
                page_of[ref] = plan.page_id
            sheet_sizes[plan.page_id] = {"w": float(geo["w"]),
                                         "h": float(geo["h"])}
            bands[plan.page_id] = dict(geo["bands"])
            page_refs = sorted(ref for block in plan.blocks for ref in block.refs)
            spec = plan.page_spec or {}
            pages.append({
                "id": plan.page_id, "sheet": sheet.id,
                "w": float(geo["w"]), "h": float(geo["h"]),
                "margin": float(spec.get("margin", cfg["margin"])),
                "frame": str(spec.get("frame", "box")),
                "title_block": dict(spec.get("title_block") or {}),
                "page_group": plan.page_token,
                "number": plan.number, "total": plan.total,
                "refs": page_refs, "blocks": moved_blocks,
                "poses": {ref: dict(page_poses[ref]) for ref in sorted(page_poses)},
                "constraint_report": best["constraint_report"],
                "bands": dict(geo["bands"]),
                "bounds": [round(v, 6) for v in geo["bounds"].as_tuple()],
                "overflow": bool(geo["overflow"]),
                # Compact textbook analog stages route cleanly on direct
                # corridors; reserving speculative text boxes there only adds
                # tiny detours and makes the label solver chase the route.
                "route_reserve_labels": not any(
                    block.kind in ("bjt_ce_amp", "opamp_network")
                    for block in plan.blocks),
            })
            total["wirelength"] += float(best["cost"]["wirelength"])
            total["crossings"] += int(best["cost"]["crossings"])
            total["area"] += float(best["cost"]["area"])
            for other, ref in best["check"].overlaps:
                diagnostics["overlaps"].append(
                    {"page": plan.page_id, "a": other, "b": ref})
            for ref in best["check"].out_of_bounds:
                diagnostics["out_of_bounds"].append(
                    {"page": plan.page_id, "ref": ref})
            for warning in plan.warnings:
                diagnostics["warnings"].append(
                    "%s: %s" % (plan.page_id, warning))
            if geo["overflow"]:
                diagnostics["page_overflow"].append(plan.page_id)
            diagnostics["constraints"].extend(best["constraint_report"])

    for row in diagnostics["constraints"]:
        if not row.get("ok", True):
            diagnostics["constraint_violations"].append(row)
    diagnostics["ok"] = (not diagnostics["overlaps"]
                         and not diagnostics["out_of_bounds"]
                         and not diagnostics["constraint_violations"])
    if cfg["strict"] and not diagnostics["ok"]:
        raise EmbedError("place.solve: layout violations %r" % (diagnostics,))
    return {
        "poses": poses,
        "sheet_sizes": sheet_sizes,
        "cost": {"wirelength": round(total["wirelength"], 6),
                 "crossings": int(total["crossings"]),
                 "area": round(total["area"], 6)},
        "page_of": page_of,
        "pages": pages,
        "blocks": blocks_out,
        "bands": bands,
        "diagnostics": diagnostics,
    }


def _port_sides(port: Any, inferred: str | None = None) -> str:
    side = getattr(port, "side", None)
    if side in ("left", "right", "top", "bottom"):
        return str(side)
    # Auto port placement: when the user did not spell out a side for a
    # passive/unspecified P() port, follow the side of the symbol pin it is
    # wired to (majority vote for multi-pin nets).  This makes high-pin-count
    # blocks (MUX8/DECODER/SHIFT_REG...) usable without side hints while
    # explicit sides and directional conventions stay untouched.
    if inferred in ("left", "right", "top", "bottom"):
        direction = str(getattr(port, "direction", "passive") or "passive")
        if direction in ("", "passive"):
            return inferred
    direction = str(getattr(port, "direction", "passive") or "passive")
    if direction == "in":
        return "left"
    if direction in ("out", "bidir"):
        return "right"
    if direction == "power":
        return "bottom"
    return inferred if inferred in ("left", "right", "top", "bottom") else "left"


def _infer_port_sides(sheet: Any, components: Mapping[str, Any],
                      symbols: Mapping[str, Any] | None) -> dict[str, str]:
    """Infer port sides from the connected symbol pins (passive ports only)."""
    if not symbols:
        return {}
    pin_dir: dict[tuple[str, str], str] = {}
    for comp in getattr(sheet, "components", []) or []:
        spec = symbols.get(str(getattr(comp, "kind", "")))
        if spec is None and isinstance(symbols, Mapping):
            # registry may expose a callable / object; fail softly
            try:
                spec = symbols.get(str(comp.kind))  # type: ignore[union-attr]
            except Exception:
                spec = None
        if spec is None:
            continue
        pins = spec.get("pins") if isinstance(spec, Mapping) else getattr(spec, "pins", None)
        for pd in pins or []:
            if isinstance(pd, Mapping):
                nm = str(pd.get("name", ""))
                dr = str(pd.get("dir", "") or "").lower()
                if dr in ("left", "right", "up", "down"):
                    pin_dir[(str(comp.ref), nm)] = dr
    out: dict[str, str] = {}
    for port in getattr(sheet, "ports", []) or []:
        if getattr(port, "side", None) in ("left", "right", "top", "bottom"):
            continue
        direct = str(getattr(port, "direction", "passive") or "passive")
        if direct not in ("", "passive"):
            continue
        net_name = str(getattr(port, "net", ""))
        votes: dict[str, int] = {}
        for net in getattr(sheet, "nets", []) or []:
            if str(getattr(net, "name", "")) != net_name:
                continue
            for pref in getattr(net, "pins", []) or []:
                comp_ref = str(getattr(pref, "component", ""))
                pin_name = str(getattr(pref, "pin", getattr(pref, "name", "")))
                dr = pin_dir.get((comp_ref, pin_name))
                if dr:
                    side = {"left": "left", "right": "right", "up": "top", "down": "bottom"}[dr]
                    votes[side] = votes.get(side, 0) + 1
            break
        if votes:
            out[str(getattr(port, "name", getattr(port, "net", "")))] = max(votes, key=votes.get)
    return out


def solve_pages(design: Design, symbols: Mapping[str, Any] | None = None,
                config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """v3 入口：返回 PageIR dict 列表（每页拥有独立 poses/坐标空间）。"""
    placement = solve(design, symbols, config)
    cfg = normalize_config(config)
    components_by_ref = _design_components(design)
    page_items = list(placement["pages"])
    sheet_by_id = {sheet.id: sheet for sheet in design.sheets}
    # 每页 refs 与 port 归属
    refs_of_page = {str(page["id"]): set(page["refs"]) for page in page_items}
    net_pages: dict[tuple[str, str], list[str]] = {}
    for page in page_items:
        sheet = sheet_by_id[str(page["sheet"])]
        page_id = str(page["id"])
        for net in sheet.nets:
            if any(str(pin.component) in refs_of_page[page_id] for pin in net.pins):
                owners = net_pages.setdefault((sheet.id, net.name), [])
                if page_id not in owners:
                    owners.append(page_id)
    out_pages: list[dict[str, Any]] = []
    sheet_page_seq: dict[str, list[str]] = {}
    for page in page_items:
        sheet_page_seq.setdefault(str(page["sheet"]), []).append(str(page["id"]))
    for index, page in enumerate(page_items):
        page_id = str(page["id"])
        sheet = sheet_by_id[str(page["sheet"])]
        refs = sorted(page["refs"])
        seq = sheet_page_seq[sheet.id]
        number = seq.index(page_id) + 1 if page_id in seq else index + 1
        sheet_total = len(seq)
        ports = []
        inferred_sides = _infer_port_sides(sheet, components_by_ref, symbols)
        for port in sheet.ports:
            net_name = str(getattr(port, "net", ""))
            owners = net_pages.get((sheet.id, net_name), [])
            if not owners and page_items:
                owners = [str(page_items[0]["id"])]
            if page_id not in owners:
                continue
            kind = "interpage" if len(owners) > 1 else "external"
            ports.append({"name": str(getattr(port, "name", net_name)),
                          "net": net_name,
                          "direction": str(getattr(port, "direction", "passive")),
                          "side": _port_sides(port, inferred_sides.get(str(getattr(port, "name", getattr(port, "net", ""))))),
                          "page": page_id, "sheet": sheet.id, "kind": kind,
                          "peers": [other for other in owners if other != page_id]})
        markers = []
        for marker in list(getattr(sheet, "markers", None) or []):
            as_dict = getattr(marker, "as_dict", None)
            if callable(as_dict):
                raw = dict(as_dict())
            elif isinstance(marker, Mapping):
                raw = dict(marker)
            else:
                raw = {"name": str(marker), "kind": "TP", "net": ""}
            net_name = str(raw.get("net", ""))
            owners = net_pages.get((sheet.id, net_name), [])
            if str(raw.get("kind", "")) == "Rail":
                if net_name in {str(net.name) for net in sheet.nets}:
                    markers.append({**raw, "page": page_id})
            elif page_id in owners:
                markers.append({**raw, "page": page_id})
        out_pages.append({
            "id": page_id, "sheet": sheet.id,
            "w": float(page["w"]), "h": float(page["h"]),
            "margin": float(page.get("margin", cfg["margin"])),
            "frame": str(page.get("frame", "box")),
            "title_block": dict(page.get("title_block") or {}),
            "unit": "cell", "number": number,
            "total": sheet_total,
            "poses": {ref: dict(pose) for ref, pose in
                      sorted((page.get("poses") or {}).items())},
            "wires": [], "junctions": [], "labels": [], "net_labels": [],
            "ports": ports,
            "components": [components_by_ref[ref].as_dict()
                           for ref in refs if ref in components_by_ref],
            "symbols": [{"ref": ref,
                         "kind": components_by_ref[ref].kind,
                         "pose": dict(page["poses"][ref])}
                        for ref in refs if ref in components_by_ref],
            "markers": markers,
            "blocks": [block for block in placement["blocks"]
                       if block["page"] == page_id],
            "bands": dict(page.get("bands") or {}),
            "overflow": bool(page.get("overflow")),
            "warnings": [warning for warning in placement["diagnostics"]["warnings"]],
            "constraint_report": list(page.get("constraint_report") or []),
            "bounds": list(page.get("bounds") or []),
        })
    return {"pages": out_pages, "page_of": placement["page_of"],
            "sheet_sizes": placement["sheet_sizes"], "cost": placement["cost"],
            "diagnostics": placement["diagnostics"]}
