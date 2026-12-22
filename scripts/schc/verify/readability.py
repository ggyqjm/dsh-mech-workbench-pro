#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Readability metric + score for a LabeledIR / RoutedIR.

Contract §5 fixes the public shape of the readability block::

    {"score": 100, "label_overlap": 0, "label_on_wire": 0,
     "crossings": 0, "wire_length": 0.0}

The analysis behind it also records details (label-on-body, off-grid vertices,
page usage) that the exam score consumes but that are not part of the frozen
report schema.

Label rectangles are taken from the labeled IR when the solver reports them
(``bbox`` or ``rect``); otherwise a conservative text box is estimated so the
metric still works on partially-built IR.  The estimate never invents a pass:
``details.estimated_rects`` counts how many boxes were guessed.
"""
from __future__ import annotations

from typing import Any, Mapping

from .. import ir
from ..geometry import Point, Rect, segment_rect_intersects
from . import drc, model

DEFAULTS: dict[str, Any] = {
    "font_pt": 10.0,
    "cell_cm": 1.0,
    "wire_budget_per_net": 6.0,
    "label_overlap_weight": 12.0,
    "label_on_wire_weight": 10.0,
    "crossing_weight": 3.0,
    "label_on_body_weight": 5.0,
    "wire_excess_weight": 0.2,
}

# Advance widths in em for a Times-like face (same grouping as the label
# solver's metric table; kept local so verify never imports the solver).
_WIDTH_EM: dict[str, float] = {}
for _ch in "0123456789":
    _WIDTH_EM[_ch] = 0.50
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _WIDTH_EM[_ch] = 0.68
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _WIDTH_EM[_ch] = 0.48
_WIDTH_EM.update({" ": 0.25, ".": 0.25, ",": 0.25, ":": 0.28, "-": 0.33,
                  "+": 0.56, "=": 0.56, "/": 0.28, "(": 0.33, ")": 0.33,
                  "μ": 0.52, "Ω": 0.72, "°": 0.40})


def _text_width_em(text: str) -> float:
    total = 0.0
    for ch in text:
        if ch in _WIDTH_EM:
            total += _WIDTH_EM[ch]
        elif ord(ch) > 0x2E80:
            total += 1.0
        else:
            total += 0.60
    return total


def _cfg(config: Mapping[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULTS)
    if config:
        out.update({k: v for k, v in config.items() if k in DEFAULTS})
    return out


def _label_rect(item: Mapping[str, Any], cfg: Mapping[str, Any],
                estimated: list[str]) -> Rect:
    for key in ("bbox", "rect"):
        raw = item.get(key)
        if isinstance(raw, (list, tuple)) and len(raw) == 4:
            a, b, c, d = [float(v) for v in raw]
            if c <= a or d <= b:          # x, y, w, h form
                return Rect(a, b, a + max(c, 0.01), b + max(d, 0.01))
            return Rect(a, b, c, d)
    text = str(item.get("text") or "")
    x = float(item.get("x", 0.0))
    y = float(item.get("y", 0.0))
    size_pt = float(item.get("size_pt", cfg["font_pt"]))
    size_cell = size_pt / 72.0 * 2.54 / float(cfg["cell_cm"])
    width = _text_width_em(text) * size_cell
    height = size_cell * 1.08
    anchor = str(item.get("anchor") or "center")
    x0 = x - width / 2.0
    if anchor in ("left", "start"):
        x0 = x
    elif anchor in ("right", "end"):
        x0 = x - width
    estimated.append(str(item.get("owner") or item.get("net") or "?"))
    return Rect(x0, y - height / 2.0, x0 + width, y + height / 2.0)


def _overlap_area(a: Rect, b: Rect) -> float:
    w = min(a.x1, b.x1) - max(a.x0, b.x0)
    h = min(a.y1, b.y1) - max(a.y0, b.y0)
    return max(0.0, w) * max(0.0, h)


def _core(rect: Rect, factor: float = 0.15) -> Rect:
    dx = rect.width * factor
    dy = rect.height * factor
    return Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 - dx, rect.y1 - dy)


def pages_by_key(table: dict[str, list[Any]], page_id: str) -> list[Any] | None:
    """Look up a page's segment list, tolerating single-page empty tags."""
    if page_id in table:
        return table[page_id]
    if "" in table and len(table) == 1:
        return table[""]
    return None


def analyze(design: ir.Design | Mapping[str, Any], routed: Any = None,
            labeled: Any = None, symbols: Any = None,
            config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    d = model.as_design(design)
    route = model.routed_dict(routed)
    lab = model.labeled_dict(labeled)
    reg = model.as_symbols(symbols)
    # 组件引脚/本体必须按布线结果中的实际摆放坐标计算；此前用默认 pose，
    # 导致引脚点全落在原点附近，所有导线拐点都被误判为 off_grid。
    placed = d
    _poses = dict(route.get("poses") or {})
    if _poses and reg:
        placed = drc._placed_design(d, _poses)
    cfg = _cfg(config)
    # The label solver publishes the exact text style it used; use it for any
    # label that carries no explicit rect instead of guessing from defaults.
    style_info = lab.get("label_style") or {}
    if "size_pt" in style_info:
        cfg["font_pt"] = float(style_info["size_pt"])
    if "cell_cm" in style_info:
        cfg["cell_cm"] = float(style_info["cell_cm"])
    wires = drc._wires(route) if ("wires" in route or route.get("opens")) else []
    # Multi-page IRs carry a page tag on every wire; do not compare geometry
    # from different page coordinate systems.
    wires_by_page: dict[str, list[Any]] = {}
    for wire in wires:
        page_id = str(wire.get("page") or "") if isinstance(wire, Mapping) else ""
        wires_by_page.setdefault(page_id, []).append(wire)
    segs_by_page: dict[str, list[Any]] = {
        page_id: drc.segments_of(page_wires)
        for page_id, page_wires in wires_by_page.items()}
    segments = drc.segments_of(wires)
    crossings = sum(drc.count_crossings(segs) for segs in segs_by_page.values())
    length = drc.wire_length(segments)

    # ---- label rectangles ----------------------------------------------
    estimated: list[str] = []
    label_items: list[dict[str, Any]] = []
    for raw in lab.get("labels") or []:
        if isinstance(raw, Mapping):
            label_items.append(dict(raw))
    for raw in lab.get("net_labels") or []:
        if isinstance(raw, Mapping):
            item = dict(raw)
            item.setdefault("kind", "net")
            label_items.append(item)
    rects = [_label_rect(item, cfg, estimated) for item in label_items]
    label_pages = [str(item.get("page") or "") for item in label_items]

    overlap_pairs: list[tuple[int, int]] = []
    for i in range(len(rects)):
        for j in range(i + 1, len(rects)):
            pi, pj = label_pages[i], label_pages[j]
            if pi and pj and pi != pj:
                continue
            area = _overlap_area(rects[i], rects[j])
            if area <= 0:
                continue
            smaller = min(rects[i].width * rects[i].height,
                          rects[j].width * rects[j].height)
            if smaller > 0 and area / smaller > 0.05:
                overlap_pairs.append((i, j))
    on_wire: list[int] = []
    for idx, rect in enumerate(rects):
        core = _core(rect)
        if core.width <= 0 or core.height <= 0:
            continue
        page_id = label_pages[idx]
        if page_id and pages_by_key(segs_by_page, page_id) is not None:
            segs = pages_by_key(segs_by_page, page_id) or []
        else:
            segs = segments
        hit = any(segment_rect_intersects(s.a, s.b, core) for s in segs)
        if hit:
            on_wire.append(idx)

    # label on body (extra detail, not part of the frozen block)
    body_rects: list[Rect] = []
    if reg:
        for geom in model.component_geometry(placed, reg).values():
            if geom.body_rect is not None:
                body_rects.append(geom.body_rect)
    on_body: list[int] = []
    for idx, rect in enumerate(rects):
        if any(_overlap_area(rect, body) > 0.02 * max(1e-6, rect.width * rect.height)
               for body in body_rects):
            on_body.append(idx)

    # ---- off-grid free vertices ----------------------------------------
    grid = float((config or {}).get("grid", drc.DEFAULTS["grid"]))
    grid_tol = float((config or {}).get("grid_tol", drc.DEFAULTS["grid_tol"]))
    pin_points: list[Point] = []
    if reg:
        for geom in model.component_geometry(placed, reg).values():
            pin_points.extend(geom.pins.values())
    # 绕器件本体的安全间距通道（body 边外扩 wire_clearance 的平行线）
    # 是正交布线主动避障产生的合法拐点，不属于任意漂移的网格外点。
    body_lanes: list[float] = []
    for _b in body_rects:
        for _e in (_b.x0, _b.x1, _b.y0, _b.y1):
            for _d in (-0.12, -0.08, -0.04, 0.0, 0.04, 0.08, 0.12):
                body_lanes.append(_e + _d)
    off_grid: list[list[float]] = []
    for seg in segments:
        for p in (seg.a, seg.b):
            if any(p.distance_to(q) <= drc.DEFAULTS["pin_tol"] for q in pin_points):
                continue
            # 导线在引脚行/列上的逃逸弯折（纯正交引线下不可避免）不属于
            # 自由布线网格点；只惩罚真正悬空的任意坐标拐点。
            if any(abs(p.x - q.x) <= drc.DEFAULTS["pin_tol"]
                   or abs(p.y - q.y) <= drc.DEFAULTS["pin_tol"]
                   for q in pin_points):
                continue
            if body_lanes and any(
                    abs(p.x - _l) <= drc.DEFAULTS["pin_tol"] * 0.5
                    or abs(p.y - _l) <= drc.DEFAULTS["pin_tol"] * 0.5
                    for _l in body_lanes):
                continue
            if abs(p.x / grid - round(p.x / grid)) > grid_tol or \
               abs(p.y / grid - round(p.y / grid)) > grid_tol:
                item = [round(p.x, 3), round(p.y, 3)]
                if item not in off_grid:
                    off_grid.append(item)

    # ---- score ----------------------------------------------------------
    net_count = sum(len(sheet.nets) for sheet in d.sheets)
    budget = cfg["wire_budget_per_net"] * max(1, net_count)
    excess = max(0.0, length - budget)
    p_overlap = cfg["label_overlap_weight"] * len(overlap_pairs)
    p_on_wire = cfg["label_on_wire_weight"] * len(on_wire)
    p_on_body = cfg["label_on_body_weight"] * len(on_body)
    p_cross = cfg["crossing_weight"] * min(crossings, 20)
    p_excess = cfg["wire_excess_weight"] * min(excess, 50)
    p_offgrid = 0.5 * min(len(off_grid), 10)
    penalty = p_overlap + p_on_wire + p_on_body + p_cross + p_excess + p_offgrid
    score = int(round(max(0.0, 100.0 - penalty)))
    status = "pass"
    if not segments and not rects:
        status = "partial"
    return {
        "score": score,
        "label_overlap": len(overlap_pairs),
        "label_on_wire": len(on_wire),
        "crossings": crossings,
        "wire_length": round(float(length), 4),
        "details": {
            "labels": len(rects),
            "estimated_rects": estimated,
            "label_on_body": len(on_body),
            "label_on_body_items": [label_items[i].get("text")
                                    for i in on_body],
            "off_grid": off_grid,
            "penalty_breakdown": {
                "label_overlap": round(p_overlap, 2),
                "label_on_wire": round(p_on_wire, 2),
                "label_on_body": round(p_on_body, 2),
                "crossings": round(p_cross, 2),
                "wire_excess": round(p_excess, 2),
                "off_grid": round(p_offgrid, 2),
            },
            "weights": {k: cfg[k] for k in (
                "label_overlap_weight", "label_on_wire_weight",
                "crossing_weight", "label_on_body_weight",
                "wire_excess_weight")},
            "overlap_pairs": [[label_items[i].get("text"),
                               label_items[j].get("text")]
                              for i, j in overlap_pairs],
            "status": status,
        },
    }


def public_block(result: Mapping[str, Any]) -> dict[str, Any]:
    """Strip the analysis details down to the frozen report block."""
    return {"score": result["score"],
            "label_overlap": result["label_overlap"],
            "label_on_wire": result["label_on_wire"],
            "crossings": result["crossings"],
            "wire_length": result["wire_length"]}


__all__ = ["DEFAULTS", "analyze", "public_block"]
