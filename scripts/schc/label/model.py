#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Label solver internal data model.

Public contract (docs/architecture/v2-contracts.md §4):
``label.solve(design, routed, symbols, config) -> LabeledIR`` adds
``labels`` and ``net_labels`` entries.  This module holds the internal
candidate/task records used by the solver; nothing here is serialized.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from ..geometry import Point, Rect


@dataclass(frozen=True)
class LabelCandidate:
    """One concrete placement of one label."""

    label_id: str
    text: str
    x: float
    y: float
    rect: Rect
    face: str
    anchor: str = "center"
    leader: tuple[tuple[float, float], ...] | None = None
    cost: float = 0.0
    order: int = 0
    _leader_segments: tuple[tuple[Point, Point], ...] = field(
        default=(), init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        leader = self.leader
        if leader:
            if len(leader) == 2:
                p0 = Point(float(leader[0][0]), float(leader[0][1]))
                p1 = Point(float(leader[1][0]), float(leader[1][1]))
                object.__setattr__(self, "_leader_segments", ((p0, p1),))
            else:
                pts = [Point(float(x), float(y)) for x, y in leader]
                object.__setattr__(self, "_leader_segments",
                                   tuple(zip(pts, pts[1:])))

    def anchor_point(self) -> Point:
        return Point(self.x, self.y)

    def leader_points(self) -> list[Point]:
        if not self._leader_segments:
            return []
        return [self._leader_segments[0][0]] + [seg[1] for seg in self._leader_segments]


@dataclass
class LabelTask:
    """A label that must be placed (component designator/value or net name)."""

    id: str
    owner: str
    kind: str
    text: str
    priority: int = 50
    bbox: Rect | None = None
    face_order: tuple[str, ...] = ()
    candidates: list[LabelCandidate] = field(default_factory=list)
    # net-label only: wire polyline used as attraction geometry
    wire_points: list[list[Point]] = field(default_factory=list)

    def valid_candidates(self) -> list[LabelCandidate]:
        return self.candidates


@dataclass
class SolverStats:
    labels: int = 0
    net_labels: int = 0
    leader: int = 0
    overlap: int = 0
    on_wire: int = 0
    out_of_page: int = 0
    font_size_pt: float = 10.0
    font_scale: float = 1.0
    search_steps: int = 0
    solver: str = "exact"
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "labels": self.labels,
            "net_labels": self.net_labels,
            "leader": self.leader,
            "overlap": self.overlap,
            "on_wire": self.on_wire,
            "out_of_page": self.out_of_page,
            "font_size_pt": self.font_size_pt,
            "font_scale": self.font_scale,
            "search_steps": self.search_steps,
            "solver": self.solver,
            "warnings": list(self.warnings),
        }


__all__ = ["LabelCandidate", "LabelTask", "SolverStats"]
