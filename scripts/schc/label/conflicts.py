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
        wire_buckets: dict[tuple[int, int], list[int]] = {}
        for index_id, (_net, p1, p2) in enumerate(self.wire_segments):
            x0 = p1.x if p1.x <= p2.x else p2.x
            x1 = p2.x if p1.x <= p2.x else p1.x
            y0 = p1.y if p1.y <= p2.y else p2.y
            y1 = p2.y if p1.y <= p2.y else p1.y
            for gx in range(int(math.floor(x0 / bucket)), int(math.floor(x1 / bucket)) + 1):
                for gy in range(int(math.floor(y0 / bucket)), int(math.floor(y1 / bucket)) + 1):
                    wire_buckets.setdefault((gx, gy), []).append(index_id)
        ink_buckets: dict[tuple[int, int], list[int]] = {}
        for index_id, (_ref, rect) in enumerate(self.symbol_rects):
            for gx in range(int(math.floor(rect.x0 / bucket)), int(math.floor(rect.x1 / bucket)) + 1):
                for gy in range(int(math.floor(rect.y0 / bucket)), int(math.floor(rect.y1 / bucket)) + 1):
                    ink_buckets.setdefault((gx, gy), []).append(index_id)
        junction_buckets: dict[tuple[int, int], list[int]] = {}
        for index_id, point in enumerate(self.junctions):
            key = (int(math.floor(point.x / bucket)), int(math.floor(point.y / bucket)))
            junction_buckets.setdefault(key, []).append(index_id)
        index = {"wire": wire_buckets, "ink": ink_buckets,
                 "junction": junction_buckets,
                 "wire_len": len(self.wire_segments),
                 "ink_len": len(self.symbol_rects),
                 "junction_len": len(self.junctions)}
        self._index = index
        return index


def _query_ids(buckets: dict[tuple[int, int], list[int]],
               x0: float, y0: float, x1: float, y1: float) -> list[int]:
    bucket = 1.0
    found: set[int] = set()
    for gx in range(int(math.floor(x0 / bucket)), int(math.floor(x1 / bucket)) + 1):
        for gy in range(int(math.floor(y0 / bucket)), int(math.floor(y1 / bucket)) + 1):
            entries = buckets.get((gx, gy))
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
    bx0 = cand.rect.x0 - clearance
    by0 = cand.rect.y0 - clearance
    bx1 = cand.rect.x1 + clearance
    by1 = cand.rect.y1 + clearance
    box = cand.rect.expand(clearance)
    for ink_id in _query_ids(index["ink"], bx0, by0, bx1, by1):
        ref, ink = obstacles.symbol_rects[ink_id]
        if ref == owner:
            continue
        if rects_overlap(box, ink):
            reasons.append("symbol:%s" % ref)
            break
    for wire_id in _query_ids(index["wire"], bx0, by0, bx1, by1):
        net, p1, p2 = obstacles.wire_segments[wire_id]
        if segment_rect_intersects(p1, p2, box):
            reasons.append("wire:%s" % net)
            break
    for junction_id in _query_ids(index["junction"], bx0, by0, bx1, by1):
        if box.contains(obstacles.junctions[junction_id]):
            reasons.append("junction")
            break
    if obstacles.page_rect is not None and not _rect_inside(cand.rect, obstacles.page_rect):
        reasons.append("page")
    for fixed_id, fixed in obstacles.fixed_rects:
        if rects_overlap(box, fixed):
            reasons.append("annotation:%s" % fixed_id)
            break
    for p1, p2 in _leader_segments(cand):
        lx0 = p1.x if p1.x <= p2.x else p2.x
        lx1 = p2.x if p1.x <= p2.x else p1.x
        ly0 = p1.y if p1.y <= p2.y else p2.y
        ly1 = p2.y if p1.y <= p2.y else p1.y
        for ink_id in _query_ids(index["ink"], lx0, ly0, lx1, ly1):
            ref, ink = obstacles.symbol_rects[ink_id]
            if ref == owner:
                continue
            if segment_rect_intersects(p1, p2, ink):
                reasons.append("leader-symbol:%s" % ref)
                break
        if any(segment_rect_intersects(p1, p2, fixed)
               for _fid, fixed in obstacles.fixed_rects):
            reasons.append("leader-annotation")
            break
    return reasons

def _rect_inside(inner: Rect, outer: Rect) -> bool:
    eps = 1e-9
    return (inner.x0 >= outer.x0 - eps and inner.y0 >= outer.y0 - eps
            and inner.x1 <= outer.x1 + eps and inner.y1 <= outer.y1 + eps)


def candidates_conflict(a: LabelCandidate, b: LabelCandidate, margin: float = 0.0) -> bool:
    """True when two candidates cannot coexist."""
    if a.label_id == b.label_id:
        return False
    if rects_overlap(a.rect, b.rect, margin):
        return True
    aleaders = a._leader_segments
    bleaders = b._leader_segments
    if not aleaders and not bleaders:
        return False
    if aleaders:
        bpad = b.rect.expand(margin)
        for p1, p2 in aleaders:
            if segment_rect_intersects(p1, p2, bpad):
                return True
    if bleaders:
        apad = a.rect.expand(margin)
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
