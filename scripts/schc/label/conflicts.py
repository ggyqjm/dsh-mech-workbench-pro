#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Conflict graph and readability predicates for schematic v2 labels.

Two levels are provided:

* ``candidate_conflicts`` — unary: a candidate against fixed geometry
  (symbol ink, wires, junctions, page frame, leader line crossings).
* ``candidates_conflict`` — pairwise: two label candidates against each other.

All predicates delegate the actual geometry to :mod:`schc.geometry`; this
module must not grow a second ``seg_cross`` / ``box_overlap`` implementation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from ..geometry import (Point, Rect, point_segment_distance, rects_overlap,
                        segment_rect_intersects, segments_intersect)
from .metrics import TextStyle, text_rect
from .model import LabelCandidate


@dataclass
class Obstacles:
    """Fixed geometry a label must avoid."""

    symbol_rects: list[tuple[str, Rect]] = field(default_factory=list)
    wire_segments: list[tuple[str, Point, Point]] = field(default_factory=list)
    junctions: list[Point] = field(default_factory=list)
    page_rect: Rect | None = None
    # Fixed page text (port names, page number, title block): labels must not
    # sit on top of these annotations.
    fixed_rects: list[tuple[str, Rect]] = field(default_factory=list)
    clearance: float = 0.05
    _index: dict | None = field(default=None, init=False, repr=False, compare=False)

    def ink_rects_for(self, owner: str | None = None) -> list[tuple[str, Rect]]:
        return [(ref, rect) for ref, rect in self.symbol_rects if ref != owner]

    def _ensure_index(self) -> dict:
        index = self._index
        if (index is not None
                and index["wire_len"] == len(self.wire_segments)
                and index["ink_len"] == len(self.symbol_rects)
                and index["junction_len"] == len(self.junctions)):
            return index
        bucket = 1.0
        floor = math.floor
        mask32 = 0xFFFFFFFF
        wire_buckets: dict[int, list[int]] = {}
        wire_bounds: list[tuple[float, float, float, float]] = []
        for index_id, (_net, p1, p2) in enumerate(self.wire_segments):
            x0 = p1.x if p1.x <= p2.x else p2.x
            x1 = p2.x if p1.x <= p2.x else p1.x
            y0 = p1.y if p1.y <= p2.y else p2.y
            y1 = p2.y if p1.y <= p2.y else p1.y
            wire_bounds.append((x0, x1, y0, y1))
            for gx in range(int(floor(x0 / bucket)), int(floor(x1 / bucket)) + 1):
                xkey = gx << 32
                for gy in range(int(floor(y0 / bucket)), int(floor(y1 / bucket)) + 1):
                    wire_buckets.setdefault(xkey ^ (gy & mask32), []).append(index_id)
        ink_buckets: dict[int, list[int]] = {}
        for index_id, (_ref, rect) in enumerate(self.symbol_rects):
            for gx in range(int(floor(rect.x0 / bucket)), int(floor(rect.x1 / bucket)) + 1):
                xkey = gx << 32
                for gy in range(int(floor(rect.y0 / bucket)), int(floor(rect.y1 / bucket)) + 1):
                    ink_buckets.setdefault(xkey ^ (gy & mask32), []).append(index_id)
        junction_buckets: dict[int, list[int]] = {}
        for index_id, point in enumerate(self.junctions):
            key = (int(floor(point.x / bucket)) << 32) ^ (int(floor(point.y / bucket)) & mask32)
            junction_buckets.setdefault(key, []).append(index_id)
        query_map: dict[int, tuple] = {}
        for key in set(wire_buckets) | set(ink_buckets) | set(junction_buckets):
            query_map[key] = (ink_buckets.get(key, ()),
                              wire_buckets.get(key, ()),
                              junction_buckets.get(key, ()))
        index = {"wire": wire_buckets, "ink": ink_buckets,
                 "junction": junction_buckets, "query": query_map,
                 "wire_bounds": wire_bounds,
                 "wire_len": len(self.wire_segments),
                 "ink_len": len(self.symbol_rects),
                 "junction_len": len(self.junctions)}
        self._index = index
        return index


def _query_ids(buckets: dict[int, list[int]],
               x0: float, y0: float, x1: float, y1: float) -> list[int]:
    floor = math.floor
    mask32 = 0xFFFFFFFF
    gx0 = int(floor(x0))
    gx1 = int(floor(x1))
    gy0 = int(floor(y0))
    gy1 = int(floor(y1))
    if gx0 == gx1 and gy0 == gy1:
        return buckets.get((gx0 << 32) ^ (gy0 & mask32)) or []
    found: set[int] = set()
    for gx in range(gx0, gx1 + 1):
        xkey = gx << 32
        for gy in range(gy0, gy1 + 1):
            entries = buckets.get(xkey ^ (gy & mask32))
            if entries:
                found.update(entries)
    if not found:
        return []
    return sorted(found)


def _leader_segments(cand: LabelCandidate) -> tuple[tuple[Point, Point], ...]:
    return cand._leader_segments


def candidate_conflicts(cand: LabelCandidate, obstacles: Obstacles,
                        owner: str | None = None) -> list[str]:
    """Return the list of hard conflicts for one candidate (empty = valid)."""
    reasons: list[str] = []
    index = obstacles._ensure_index()
    clearance = obstacles.clearance
    rect = cand.rect
    bx0 = rect.x0 - clearance
    by0 = rect.y0 - clearance
    bx1 = rect.x1 + clearance
    by1 = rect.y1 + clearance
    box = rect.expand(clearance)
    # All three obstacle maps share the same candidate bbox; compute the
    # bucket window once instead of three separate _query_ids walks.
    floor = math.floor
    mask32 = 0xFFFFFFFF
    gx0 = int(floor(bx0))
    gx1 = int(floor(bx1))
    gy0 = int(floor(by0))
    gy1 = int(floor(by1))
    ink_map = index["ink"]
    wire_map = index["wire"]
    junction_map = index["junction"]
    if gx0 == gx1 and gy0 == gy1:
        key = (gx0 << 32) ^ (gy0 & mask32)
        ink_ids = ink_map.get(key) or ()
        wire_ids = wire_map.get(key) or ()
        junction_ids = junction_map.get(key) or ()
    else:
        ink_set: set[int] = set()
        wire_set: set[int] = set()
        junction_set: set[int] = set()
        for gx in range(gx0, gx1 + 1):
            xkey = gx << 32
            for gy in range(gy0, gy1 + 1):
                key = xkey ^ (gy & mask32)
                entries = ink_map.get(key)
                if entries:
                    ink_set.update(entries)
                entries = wire_map.get(key)
                if entries:
                    wire_set.update(entries)
                entries = junction_map.get(key)
                if entries:
                    junction_set.update(entries)
        ink_ids = sorted(ink_set) if ink_set else ()
        wire_ids = sorted(wire_set) if wire_set else ()
        junction_ids = sorted(junction_set) if junction_set else ()
    eps = 1e-9
    for ink_id in ink_ids:
        ref, ink = obstacles.symbol_rects[ink_id]
        if ref == owner:
            continue
        if not (box.x1 < ink.x0 - eps or ink.x1 < box.x0 - eps
                or box.y1 < ink.y0 - eps or ink.y1 < box.y0 - eps):
            reasons.append("symbol:%s" % ref)
            break
    wire_bounds = index["wire_bounds"]
    wire_segments = obstacles.wire_segments
    for wire_id in wire_ids:
        wx0, wx1, wy0, wy1 = wire_bounds[wire_id]
        if (wx1 < box.x0 - eps or box.x1 < wx0 - eps
                or wy1 < box.y0 - eps or box.y1 < wy0 - eps):
            continue
        _net, p1, p2 = wire_segments[wire_id]
        if segment_rect_intersects(p1, p2, box):
            reasons.append("wire:%s" % _net)
            break
    junctions = obstacles.junctions
    for junction_id in junction_ids:
        point = junctions[junction_id]
        if (box.x0 - eps <= point.x <= box.x1 + eps
                and box.y0 - eps <= point.y <= box.y1 + eps):
            reasons.append("junction")
            break
    if obstacles.page_rect is not None and not _rect_inside(rect, obstacles.page_rect):
        reasons.append("page")
    fixed_rects = obstacles.fixed_rects
    for fixed_id, fixed in fixed_rects:
        if not (box.x1 < fixed.x0 - eps or fixed.x1 < box.x0 - eps
                or box.y1 < fixed.y0 - eps or fixed.y1 < box.y0 - eps):
            reasons.append("annotation:%s" % fixed_id)
            break
    for p1, p2 in _leader_segments(cand):
        lx0 = p1.x if p1.x <= p2.x else p2.x
        lx1 = p2.x if p1.x <= p2.x else p1.x
        ly0 = p1.y if p1.y <= p2.y else p2.y
        ly1 = p2.y if p1.y <= p2.y else p1.y
        for ink_id in _query_ids(ink_map, lx0 - eps, ly0 - eps, lx1 + eps, ly1 + eps):
            ref, ink = obstacles.symbol_rects[ink_id]
            if ref == owner:
                continue
            if segment_rect_intersects(p1, p2, ink):
                reasons.append("leader-symbol:%s" % ref)
                break
        for _fid, fixed in fixed_rects:
            if not (max(p1.x, p2.x) < fixed.x0 - eps
                    or min(p1.x, p2.x) > fixed.x1 + eps
                    or max(p1.y, p2.y) < fixed.y0 - eps
                    or min(p1.y, p2.y) > fixed.y1 + eps):
                if segment_rect_intersects(p1, p2, fixed):
                    reasons.append("leader-annotation")
                    break
        else:
            continue
        break
    return reasons

def candidate_valid(cand: LabelCandidate, obstacles: Obstacles,
                    owner: str | None = None) -> bool:
    """Boolean-only fast path of :func:`candidate_conflicts`.

    Used by the unary filter, which only needs validity and discards reason
    strings.  Buckets are queried through one combined map and iterated
    directly: the candidate box spans 1-2 cells, so avoiding per-call sets,
    sorted id lists and reason formatting is substantially cheaper.
    """
    index = obstacles._ensure_index()
    clearance = obstacles.clearance
    rect = cand.rect
    bx0 = rect.x0 - clearance
    by0 = rect.y0 - clearance
    bx1 = rect.x1 + clearance
    by1 = rect.y1 + clearance
    eps = 1e-9
    box = Rect(rect.x0 - clearance, rect.y0 - clearance,
               rect.x1 + clearance, rect.y1 + clearance)
    page = obstacles.page_rect
    if page is not None and (rect.x0 < page.x0 - eps
                             or rect.y0 < page.y0 - eps
                             or rect.x1 > page.x1 + eps
                             or rect.y1 > page.y1 + eps):
        return False
    floor = math.floor
    gx0 = floor(bx0)
    gx1 = floor(bx1)
    gy0 = floor(by0)
    gy1 = floor(by1)
    query_map = index["query"]
    symbol_rects = obstacles.symbol_rects
    wire_bounds = index["wire_bounds"]
    wire_segments = obstacles.wire_segments
    junctions = obstacles.junctions
    if gx0 == gx1 and gy0 == gy1:
        entries_list = (query_map.get((gx0 << 32) ^ (gy0 & 0xFFFFFFFF)),)
    else:
        entries_list = []
        for gx in range(gx0, gx1 + 1):
            xkey = gx << 32
            for gy in range(gy0, gy1 + 1):
                entry = query_map.get(xkey ^ (gy & 0xFFFFFFFF))
                if entry is not None:
                    entries_list.append(entry)
        entries_list = tuple(entries_list)
    for entry in entries_list:
        if entry is None:
            continue
        ink_ids, wire_ids, junction_ids = entry
        for ink_id in ink_ids:
            ref, ink = symbol_rects[ink_id]
            if ref == owner:
                continue
            if not (bx1 < ink.x0 - eps or ink.x1 < bx0 - eps
                    or by1 < ink.y0 - eps or ink.y1 < by0 - eps):
                return False
        for wire_id in wire_ids:
            wx0, wx1, wy0, wy1 = wire_bounds[wire_id]
            if (wx1 < bx0 - eps or bx1 < wx0 - eps
                    or wy1 < by0 - eps or by1 < wy0 - eps):
                continue
            _net, p1, p2 = wire_segments[wire_id]
            if segment_rect_intersects(p1, p2, box):
                return False
        for junction_id in junction_ids:
            point = junctions[junction_id]
            if (bx0 - eps <= point.x <= bx1 + eps
                    and by0 - eps <= point.y <= by1 + eps):
                return False
    for fixed_id, fixed in obstacles.fixed_rects:
        if not (bx1 < fixed.x0 - eps or fixed.x1 < bx0 - eps
                or by1 < fixed.y0 - eps or fixed.y1 < by0 - eps):
            return False
    for p1, p2 in cand._leader_segments:
        lx0 = p1.x if p1.x <= p2.x else p2.x
        lx1 = p2.x if p1.x <= p2.x else p1.x
        ly0 = p1.y if p1.y <= p2.y else p2.y
        ly1 = p2.y if p1.y <= p2.y else p1.y
        lx0 -= eps
        ly0 -= eps
        lx1 += eps
        ly1 += eps
        lgx0 = floor(lx0)
        lgx1 = floor(lx1)
        lgy0 = floor(ly0)
        lgy1 = floor(ly1)
        if lgx0 == lgx1 and lgy0 == lgy1:
            entry = query_map.get((lgx0 << 32) ^ (lgy0 & 0xFFFFFFFF))
            if entry is not None:
                for ink_id in entry[0]:
                    ref, ink = symbol_rects[ink_id]
                    if ref != owner and segment_rect_intersects(p1, p2, ink):
                        return False
        else:
            for gx in range(lgx0, lgx1 + 1):
                xkey = gx << 32
                for gy in range(lgy0, lgy1 + 1):
                    entry = query_map.get(xkey ^ (gy & 0xFFFFFFFF))
                    if entry is None:
                        continue
                    for ink_id in entry[0]:
                        ref, ink = symbol_rects[ink_id]
                        if ref != owner and segment_rect_intersects(p1, p2, ink):
                            return False
        for _fid, fixed in obstacles.fixed_rects:
            if not (lx1 < fixed.x0 - eps or fixed.x1 < lx0 - eps
                    or ly1 < fixed.y0 - eps or fixed.y1 < ly0 - eps):
                if segment_rect_intersects(p1, p2, fixed):
                    return False
    return True


def _rect_inside(inner: Rect, outer: Rect) -> bool:
    eps = 1e-9
    return (inner.x0 >= outer.x0 - eps and inner.y0 >= outer.y0 - eps
            and inner.x1 <= outer.x1 + eps and inner.y1 <= outer.y1 + eps)


def candidates_conflict(a: LabelCandidate, b: LabelCandidate, margin: float = 0.0,
                        a_pad: Rect | None = None,
                        b_pad: Rect | None = None) -> bool:
    """True when two candidates cannot coexist.

    Optional pre-expanded ``a_pad`` / ``b_pad`` let hot loops reuse padded
    rects across many pair tests instead of allocating two Rects per call.
    """
    if a.label_id == b.label_id:
        return False
    if rects_overlap(a.rect, b.rect, margin):
        return True
    aleaders = a._leader_segments
    bleaders = b._leader_segments
    if not aleaders and not bleaders:
        return False
    if aleaders:
        bpad = b_pad if b_pad is not None else b.rect.expand(margin)
        for p1, p2 in aleaders:
            if segment_rect_intersects(p1, p2, bpad):
                return True
    if bleaders:
        apad = a_pad if a_pad is not None else a.rect.expand(margin)
        for p1, p2 in bleaders:
            if segment_rect_intersects(p1, p2, apad):
                return True
    # Leader-leader crossings are a visual defect as well.
    if aleaders and bleaders:
        for a1, a2 in aleaders:
            for b1, b2 in bleaders:
                if segments_intersect(a1, a2, b1, b2):
                    return True
    return False


def _candidate_envelope(cand: LabelCandidate, margin: float) -> Rect:
    rect = cand.rect
    for p1, p2 in _leader_segments(cand):
        rect = rect.union(Rect(min(p1.x, p2.x), min(p1.y, p2.y),
                               max(p1.x, p2.x), max(p1.y, p2.y)))
    return rect.expand(margin)


def build_conflict_map(candidates_by_label: dict[str, list[LabelCandidate]],
                       margin: float = 0.08,
                       bucket: float = 1.0) -> dict[tuple[str, int], set[tuple[str, int]]]:
    """Spatial-hash the pairwise conflict graph between candidates of labels.

    Keys are ``(label_id, candidate.order)``.  Only cross-label conflicts are
    recorded; same-label candidates are mutually exclusive by construction.
    """
    grid: dict[tuple[int, int], list[tuple[str, int]]] = {}
    envs: dict[tuple[str, int], Rect] = {}
    for label_id, cands in candidates_by_label.items():
        for cand in cands:
            key = (label_id, cand.order)
            env = _candidate_envelope(cand, margin)
            envs[key] = env
            x0 = int(math.floor(env.x0 / bucket))
            x1 = int(math.floor(env.x1 / bucket))
            y0 = int(math.floor(env.y0 / bucket))
            y1 = int(math.floor(env.y1 / bucket))
            for gx in range(x0, x1 + 1):
                for gy in range(y0, y1 + 1):
                    grid.setdefault((gx, gy), []).append(key)
    conflicts: dict[tuple[str, int], set[tuple[str, int]]] = {}
    checked: set[tuple[tuple[str, int], tuple[str, int]]] = set()
    for bucket_items in grid.values():
        if len(bucket_items) < 2:
            continue
        for i in range(len(bucket_items)):
            ka = bucket_items[i]
            for j in range(i + 1, len(bucket_items)):
                kb = bucket_items[j]
                if ka[0] == kb[0]:
                    continue
                pair = (ka, kb) if ka < kb else (kb, ka)
                if pair in checked:
                    continue
                checked.add(pair)
                ca = _find_candidate(candidates_by_label, ka)
                cb = _find_candidate(candidates_by_label, kb)
                if ca is None or cb is None:
                    continue
                if not rects_overlap(envs[ka], envs[kb]):
                    continue
                if candidates_conflict(ca, cb, margin):
                    conflicts.setdefault(ka, set()).add(kb)
                    conflicts.setdefault(kb, set()).add(ka)
    return conflicts


def _find_candidate(candidates_by_label: dict[str, list[LabelCandidate]],
                    key: tuple[str, int]) -> LabelCandidate | None:
    for cand in candidates_by_label.get(key[0], []):
        if cand.order == key[1]:
            return cand
    return None


def validate_labeled(labeled: dict, style: TextStyle,
                     wire_segments: list[tuple[str, Point, Point]],
                     page_rect: Rect | None = None,
                     clearance: float = 0.05) -> dict:
    """Independent readability check on a serialized LabeledIR.

    Returns ``{"label_overlap": n, "label_on_wire": m, "out_of_page": k,
    "details": [...]}``.  The counts are pair counts (a label overlapping two
    others counts twice), matching verify.Report readability semantics.
    """
    entries: list[dict] = []
    for item in list(labeled.get("labels") or []) + list(labeled.get("net_labels") or []):
        text = str(item.get("text", ""))
        x = float(item.get("x", 0.0))
        y = float(item.get("y", 0.0))
        rect = text_rect(x, y, text, style)
        entries.append({"owner": item.get("owner", item.get("net", "")),
                        "kind": item.get("kind", "net"), "text": text,
                        "x": x, "y": y, "rect": rect})
    overlap = 0
    on_wire = 0
    out_of_page = 0
    details: list[str] = []
    for i in range(len(entries)):
        a = entries[i]
        for j in range(i + 1, len(entries)):
            b = entries[j]
            if rects_overlap(a["rect"], b["rect"]):
                overlap += 1
                details.append("overlap:%s:%s" % (a["owner"], b["owner"]))
        box = a["rect"].expand(clearance)
        for net, p1, p2 in wire_segments:
            if segment_rect_intersects(p1, p2, box):
                on_wire += 1
                details.append("on-wire:%s:%s" % (a["owner"], net))
                break
        if page_rect is not None and not _rect_inside(a["rect"], page_rect):
            out_of_page += 1
            details.append("out-of-page:%s" % (a["owner"],))
    return {"label_overlap": overlap, "label_on_wire": on_wire,
            "out_of_page": out_of_page, "details": details,
            "label_count": len(entries)}


def wire_segments_from_routed(routed: dict) -> list[tuple[str, Point, Point]]:
    """Flatten RoutedIR wires into ``(net, p1, p2)`` segments."""
    segments: list[tuple[str, Point, Point]] = []
    for wire in routed.get("wires") or []:
        net = str(wire.get("net", ""))
        pts = [Point(float(p[0]), float(p[1])) for p in wire.get("points") or []]
        for i in range(len(pts) - 1):
            if pts[i].distance_to(pts[i + 1]) > 1e-9:
                segments.append((net, pts[i], pts[i + 1]))
    return segments


def junction_points(routed: dict) -> list[Point]:
    return [Point(float(j.get("x", 0.0)), float(j.get("y", 0.0)))
            for j in routed.get("junctions") or []]


__all__ = ["Obstacles", "candidate_conflicts", "candidates_conflict",
           "build_conflict_map", "validate_labeled", "wire_segments_from_routed",
           "junction_points"]
