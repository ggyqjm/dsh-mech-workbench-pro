#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Candidate-face generation for the global label solver.

A label is never placed by one local rule: every label gets a *candidate
surface* (the eight faces around its owner, tangential slides and radial
"leader line" positions).  The solver then picks one candidate per label under
a global non-overlap / non-wire-crossing constraint.

All boxes are axis-aligned in page coordinates (y down).
"""
from __future__ import annotations

import math

from ..geometry import Point, Rect
from .metrics import TextStyle, text_size
from .model import LabelCandidate, LabelTask

_FACES = ("above", "below", "right", "left",
          "above-right", "above-left", "below-right", "below-left")

_SLIDES = (0.0, 0.10, -0.10, 0.20, -0.20, 0.32, -0.32, 0.45, -0.45,
           0.60, -0.60, 0.80, -0.80, 1.00, -1.00, 1.25, -1.25)

_RADIAL_STEPS = (0.30, 0.55, 0.85, 1.20, 1.65, 2.20, 2.90, 3.70)


def face_order_for(bbox: Rect, kind: str = "") -> tuple[str, ...]:
    """Preferred face order for a symbol of the given box shape."""
    if kind in ("designator", "value") and bbox.width > bbox.height * 1.15:
        return ("above", "below", "right", "left",
                "above-right", "above-left", "below-right", "below-left")
    if bbox.height > bbox.width * 1.15:
        return ("right", "left", "above", "below",
                "above-right", "below-left", "above-left", "below-right")
    return ("right", "above", "below", "left",
            "above-right", "below-right", "above-left", "below-left")


def face_box(bbox: Rect, face: str, width: float, height: float, gap: float) -> Rect:
    """Text rectangle for *face* around *bbox* at a given gap."""
    cx = (bbox.x0 + bbox.x1) / 2.0
    cy = (bbox.y0 + bbox.y1) / 2.0
    if face == "above":
        return Rect(cx - width / 2.0, bbox.y0 - gap - height,
                    cx + width / 2.0, bbox.y0 - gap)
    if face == "below":
        return Rect(cx - width / 2.0, bbox.y1 + gap,
                    cx + width / 2.0, bbox.y1 + gap + height)
    if face == "right":
        return Rect(bbox.x1 + gap, cy - height / 2.0,
                    bbox.x1 + gap + width, cy + height / 2.0)
    if face == "left":
        return Rect(bbox.x0 - gap - width, cy - height / 2.0,
                    bbox.x0 - gap, cy + height / 2.0)
    if face == "above-right":
        return Rect(bbox.x1 + gap, bbox.y0 - gap - height,
                    bbox.x1 + gap + width, bbox.y0 - gap)
    if face == "above-left":
        return Rect(bbox.x0 - gap - width, bbox.y0 - gap - height,
                    bbox.x0 - gap, bbox.y0 - gap)
    if face == "below-right":
        return Rect(bbox.x1 + gap, bbox.y1 + gap,
                    bbox.x1 + gap + width, bbox.y1 + gap + height)
    if face == "below-left":
        return Rect(bbox.x0 - gap - width, bbox.y1 + gap,
                    bbox.x0 - gap, bbox.y1 + gap + height)
    raise ValueError("unknown face %r" % (face,))


def face_anchor(bbox: Rect, face: str, target: Point) -> Point:
    """Attachment point on the owner bbox for a leader line."""
    cx = min(max(target.x, bbox.x0), bbox.x1)
    cy = min(max(target.y, bbox.y0), bbox.y1)
    if face.startswith("above"):
        return Point(cx, bbox.y0)
    if face.startswith("below"):
        return Point(cx, bbox.y1)
    if face == "right":
        return Point(bbox.x1, cy)
    if face == "left":
        return Point(bbox.x0, cy)
    return Point(cx, cy)


def _clamp_to_rect(point: Point, rect: Rect) -> Point:
    return Point(min(max(point.x, rect.x0), rect.x1),
                 min(max(point.y, rect.y0), rect.y1))


def leader_path(rect: Rect, anchor: Point, face: str) -> tuple[tuple[float, float], ...]:
    """Straight leader from the label box edge to the owner attachment.

    A diagonal leader is deliberately *not* orthogonal: it must read as an
    annotation pointer, never as a wire.  The renderer additionally puts a
    small filled arrowhead at the anchor end.
    """
    start = _clamp_to_rect(anchor, rect)
    return ((start.x, start.y), (anchor.x, anchor.y))


def _candidate(task: LabelTask, rect: Rect, face: str, style: TextStyle,
               cost: float, order: int, center: Point | None = None,
               leader: tuple[tuple[float, float], ...] | None = None) -> LabelCandidate:
    if center is None:
        cx = (rect.x0 + rect.x1) / 2.0
        cy = (rect.y0 + rect.y1) / 2.0
    else:
        cx, cy = center.x, center.y
    return LabelCandidate(label_id=task.id, text=task.text,
                          x=cx, y=cy,
                          rect=rect, face=face, anchor="center",
                          leader=leader, cost=cost, order=order)


def build_component_candidates(task: LabelTask, style: TextStyle,
                               config: dict) -> list[LabelCandidate]:
    """Build the candidate surface for one component label."""
    bbox = task.bbox
    if bbox is None:
        return []
    width, height = text_size(task.text, style)
    gap0 = float(config.get("face_gap", 0.22))
    face_order = task.face_order or face_order_for(bbox, task.kind)
    kind_bias = 0.0 if task.kind == "designator" else 0.35
    out: list[LabelCandidate] = []
    order = 0
    for rank, face in enumerate(face_order):
        base = face_box(bbox, face, width, height, gap0)
        base_cost = rank * 0.9 + kind_bias
        # Tangential slides keep the label on the same face but let a pair of
        # labels (designator + value) stack side by side.
        slides = _SLIDES if face in ("above", "below", "right", "left") else (0.0,)
        for slide in slides:
            rect = base
            if slide:
                dx, dy = ((slide, 0.0) if face in ("above", "below")
                          else (0.0, slide))
                rect = Rect(rect.x0 + dx, rect.y0 + dy, rect.x1 + dx, rect.y1 + dy)
            cost = base_cost + abs(slide) * 0.55
            out.append(_candidate(task, rect, face, style, cost, order))
            order += 1
        # Radial leader-line candidates: keep text legible when the immediate
        # face is occupied by a wire or a neighbouring symbol.  Long leaders
        # may slide along the face tangent so stacked components can route
        # their labels into the free channel beside the stack.
        radial_slides = ((0.0, 0.45, -0.45, 0.9, -0.9, 1.5, -1.5)
                         if face in ("above", "below", "right", "left") else (0.0,))
        for step in _RADIAL_STEPS:
            gap = gap0 + step
            base_radial = face_box(bbox, face, width, height, gap)
            for slide in radial_slides:
                rect = base_radial
                if slide:
                    dx, dy = ((slide, 0.0) if face in ("above", "below")
                              else (0.0, slide))
                    rect = Rect(rect.x0 + dx, rect.y0 + dy,
                                rect.x1 + dx, rect.y1 + dy)
                cx = (rect.x0 + rect.x1) / 2.0
                cy = (rect.y0 + rect.y1) / 2.0
                # face_anchor + leader_path without intermediate Point objects
                ax = cx if cx >= bbox.x0 else bbox.x0
                if ax > bbox.x1:
                    ax = bbox.x1
                ay = cy if cy >= bbox.y0 else bbox.y0
                if ay > bbox.y1:
                    ay = bbox.y1
                if face.startswith("above"):
                    ay = bbox.y0
                elif face.startswith("below"):
                    ay = bbox.y1
                elif face == "right":
                    ax = bbox.x1
                elif face == "left":
                    ax = bbox.x0
                sx = ax if ax >= rect.x0 else rect.x0
                if sx > rect.x1:
                    sx = rect.x1
                sy = ay if ay >= rect.y0 else rect.y0
                if sy > rect.y1:
                    sy = rect.y1
                path = ((sx, sy), (ax, ay))
                length = math.hypot(ax - sx, ay - sy)
                cand = LabelCandidate(
                    label_id=task.id, text=task.text, x=cx, y=cy,
                    rect=rect, face=face, anchor="center", leader=path,
                    cost=base_cost + 0.9 + length * 0.65 + abs(slide) * 0.08,
                    order=order)
                out.append(cand)
                order += 1
    return out


def build_net_candidates(task: LabelTask, style: TextStyle,
                         config: dict) -> list[LabelCandidate]:
    """Candidates for a net label: alongside wire segments and past endpoints."""
    width, height = text_size(task.text, style)
    gap = float(config.get("wire_label_gap", 0.18))
    out: list[LabelCandidate] = []
    order = 0
    for poly in task.wire_points:
        if len(poly) < 2:
            continue
        # Past-end labels first: a net name traditionally sits at a wire end.
        for end_index, neighbor_index in ((0, 1), (-1, -2)):
            p = poly[end_index]
            q = poly[neighbor_index]
            dx, dy = p.x - q.x, p.y - q.y
            length = math.hypot(dx, dy)
            if length < 1e-9:
                continue
            ux, uy = dx / length, dy / length
            if abs(ux) >= abs(uy):
                cx = p.x + ux * (width / 2.0 + gap)
                cy = p.y
            else:
                cx = p.x
                cy = p.y + uy * (height / 2.0 + gap)
            rect = Rect(cx - width / 2.0, cy - height / 2.0,
                        cx + width / 2.0, cy + height / 2.0)
            out.append(_candidate(task, rect, "end", style, 0.15 + abs(uy) * 0.05, order))
            order += 1
        for i in range(len(poly) - 1):
            p, q = poly[i], poly[i + 1]
            mx, my = (p.x + q.x) / 2.0, (p.y + q.y) / 2.0
            dx, dy = q.x - p.x, q.y - p.y
            if abs(dx) >= abs(dy):
                for side, sign in (("above", -1.0), ("below", 1.0)):
                    cy = my + sign * (height / 2.0 + gap)
                    rect = Rect(mx - width / 2.0, cy - height / 2.0,
                                mx + width / 2.0, cy + height / 2.0)
                    out.append(_candidate(task, rect, side, style, 0.55 + 0.1 * i, order))
                    order += 1
            else:
                for side, sign in (("right", 1.0), ("left", -1.0)):
                    cx = mx + sign * (width / 2.0 + gap)
                    rect = Rect(cx - width / 2.0, my - height / 2.0,
                                cx + width / 2.0, my + height / 2.0)
                    out.append(_candidate(task, rect, side, style, 0.55 + 0.1 * i, order))
                    order += 1
    return out


__all__ = ["face_order_for", "face_box", "face_anchor", "leader_path",
           "build_component_candidates", "build_net_candidates"]
