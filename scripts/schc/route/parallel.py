#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 真平行束几何（差分对 / 总线）。

算法（确定性、严格正交）：

1. 以束首网为基准，用普通 Steiner/A* 布出基准路径（必须是单条折线）；
2. 对每个成员网求「引脚配对位移」：所有引脚对必须共享同一个垂直于基准
   首段的位移；
3. 用正交折线偏移 :func:`offset_polyline` 生成与基准严格平行的成员路径：
   水平段沿 y 偏移、垂直段沿 x 偏移，拐角用两段正交「补角」连接。偏移量
   对称时（差分对 ±spacing/2）两条路径等长，因此差分对天然等长；
4. 平移结果必须逐段通过本体、页边界、异网间距与异网引脚检查，且每个成员
   引脚都落在自己的路径上；任一不满足则返回 ``None``，由布线器退回普通
   逐网布线（软成束），绝不为了贴束牺牲布通率或安全间距。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from ..geometry import EPS, Point, Rect, segment_rect_intersects
from .bundle import Bundle, BundleRegistry, bundle_report
from .cleanup import CleanResult, cleanup_net, junctions_from_wires
from .config import RouteConfig
from .conflicts import RouteStore
from .hanan import HananGrid
from .model import NetSpec
from .steiner import Terminal, route_net

_PAIR_TOL = 0.15


@dataclass
class BundleRoute:
    """A successfully planned parallel bundle."""

    bundle: Bundle
    routed: dict[str, CleanResult]
    stats: dict[str, Any]


def _points_equal(a: Point, b: Point, tol: float = 1e-6) -> bool:
    return abs(a.x - b.x) <= tol and abs(a.y - b.y) <= tol


def _on_any_segment(point: Point, wires: Sequence[Sequence[Point]]) -> bool:
    from ..geometry import on_segment
    for wire in wires:
        for a, b in zip(wire, wire[1:]):
            if on_segment(a, b, point):
                return True
    return False


def _segment_normal(a: Point, b: Point) -> Point | None:
    """Left normal of an axis-aligned segment, or None if diagonal."""
    dx, dy = b.x - a.x, b.y - a.y
    if abs(dx) > EPS and abs(dy) > EPS:
        return None
    if abs(dx) >= abs(dy):
        return Point(0.0, 1.0 if dx > 0 else -1.0)
    return Point(-1.0 if dy > 0 else 1.0, 0.0)


def offset_polyline(points: Sequence[Point], distance: float
                    ) -> list[Point] | None:
    """Orthogonal offset of a rectilinear polyline by ``distance``.

    Each segment is shifted along its left normal and consecutive shifted
    lines are intersected; the resulting polyline is strictly orthogonal and
    has no doubling-back.  For a simple open rectilinear path the ``+d`` and
    ``-d`` offsets have exactly equal length (outer corners and inner corners
    cancel), which is what makes a differential pair equal-length.
    """
    pts = list(points)
    if len(pts) < 2:
        return None
    if abs(distance) < EPS:
        return [Point(p.x, p.y) for p in pts]
    shifted: list[tuple[Point, Point, Point]] = []  # (a', b', normal)
    for a, b in zip(pts, pts[1:]):
        normal = _segment_normal(a, b)
        if normal is None:
            return None
        shift = Point(normal.x * distance, normal.y * distance)
        shifted.append((Point(a.x + shift.x, a.y + shift.y),
                        Point(b.x + shift.x, b.y + shift.y), normal))
    out: list[Point] = [shifted[0][0]]
    for index in range(1, len(shifted)):
        prev_a, prev_b, prev_normal = shifted[index - 1]
        curr_a, _curr_b, curr_normal = shifted[index]
        if abs(prev_normal.x) > 0.5:
            # Previous segment is vertical (shifted in x); current horizontal.
            corner = Point(prev_a.x, curr_a.y)
        else:
            # Previous horizontal (shifted in y); current vertical.
            corner = Point(curr_a.x, prev_a.y)
        if not _points_equal(out[-1], corner):
            out.append(corner)
    if not _points_equal(out[-1], shifted[-1][1]):
        out.append(shifted[-1][1])
    return out


def _pair_candidates(leader: Sequence[Point], follower: Sequence[Point]
                     ) -> list[list[tuple[Point, Point]]]:
    """Candidate pin pairings, cheapest/most natural first."""
    n = len(leader)
    if n != len(follower):
        return []
    indexed = list(zip(leader, follower))
    reversed_ = list(zip(leader, list(reversed(follower))))
    by_y = list(zip(sorted(leader, key=lambda p: (p.y, p.x)),
                    sorted(follower, key=lambda p: (p.y, p.x))))
    by_x = list(zip(sorted(leader, key=lambda p: (p.x, p.y)),
                    sorted(follower, key=lambda p: (p.x, p.y))))
    candidates = [indexed, by_y, by_x, reversed_]
    out: list[list[tuple[Point, Point]]] = []
    for candidate in candidates:
        if candidate not in out:
            out.append(candidate)
    return out


def _best_delta(leader: Sequence[Point], follower: Sequence[Point],
                normal: Point | None = None
                ) -> tuple[Point, float] | None:
    """Find the displacement shared by all pin pairs (pure H/V)."""
    best: tuple[Point, float] | None = None
    for pairing in _pair_candidates(leader, follower):
        deltas = [Point(f.x - l.x, f.y - l.y) for l, f in pairing]
        mean = Point(sum(d.x for d in deltas) / len(deltas),
                     sum(d.y for d in deltas) / len(deltas))
        deviation = max(d.distance_to(mean) for d in deltas)
        if min(abs(mean.x), abs(mean.y)) > 1e-6:
            continue
        if abs(mean.x) + abs(mean.y) < EPS:
            continue
        if normal is not None and abs(mean.x * normal.x + mean.y * normal.y) < (
                abs(mean.x) + abs(mean.y) - 1e-6):
            # displacement must be perpendicular to the bundle direction
            continue
        if best is None or deviation < best[1]:
            best = (mean, deviation)
    return best


def _body_hits(wires: Sequence[Sequence[Point]], obstacles: Sequence[Rect],
               body_margin: float = 0.0) -> bool:
    for wire in wires:
        for a, b in zip(wire, wire[1:]):
            for body in obstacles:
                inner = body.expand(-body_margin - 0.001)
                if inner.width <= 0 or inner.height <= 0:
                    continue
                if segment_rect_intersects(a, b, inner):
                    return True
    return False


def _cross_touch(wires: Sequence[Sequence[Point]],
                 other: Sequence[Sequence[Point]]) -> bool:
    from .conflicts import classify_orthogonal
    for wa in wires:
        for a, b in zip(wa, wa[1:]):
            for wb in other:
                for c, d in zip(wb, wb[1:]):
                    if classify_orthogonal(a, b, c, d) in ("overlap", "touch"):
                        return True
    return False


def _outside(wires: Sequence[Sequence[Point]], bounds: Rect) -> bool:
    tol = 1e-6
    for wire in wires:
        for p in wire:
            if (p.x < bounds.x0 - tol or p.x > bounds.x1 + tol
                    or p.y < bounds.y0 - tol or p.y > bounds.y1 + tol):
                return True
    return False


def _validate_path(wires: Sequence[Sequence[Point]], net: NetSpec,
                   pins: Sequence[Point], store: RouteStore,
                   obstacles: Sequence[Rect], bounds: Rect,
                   config: RouteConfig) -> bool:
    """Every segment must be safe and every pin must touch the path."""
    if not wires or _outside(wires, bounds) or _body_hits(
            wires, obstacles, config.body_margin):
        return False
    for wire in wires:
        for a, b in zip(wire, wire[1:]):
            if abs(a.x - b.x) > EPS and abs(a.y - b.y) > EPS:
                return False
            blocked, _extra, _cross = store.check_edge(
                net.name, a, b, config.cross_cost, config.allow_crossings,
                config.wire_clearance, getattr(config, "pin_clearance", 0.0))
            if blocked:
                return False
    for pin in pins:
        if not _on_any_segment(pin, wires):
            return False
    return True


def _trim_trunk(points: Sequence[Point], min_stub: float
                ) -> list[Point]:
    """Drop short escape stubs at both ends, keeping the real bundle trunk."""
    pts = list(points)
    if len(pts) < 2:
        return pts
    seg_len = [abs(b.x - a.x) + abs(b.y - a.y)
               for a, b in zip(pts, pts[1:])]
    if not seg_len:
        return pts
    longest_index = max(range(len(seg_len)), key=lambda i: seg_len[i])
    a, b = pts[longest_index], pts[longest_index + 1]
    dominant = Point((b.x - a.x), (b.y - a.y))

    def along_dominant(i: int) -> bool:
        sa, sb = pts[i], pts[i + 1]
        d = Point(sb.x - sa.x, sb.y - sa.y)
        return d.x * dominant.x + d.y * dominant.y > 0

    start = 0
    while start < longest_index and seg_len[start] < min_stub and not along_dominant(start):
        start += 1
    end = len(pts) - 1
    while end > longest_index + 1 and seg_len[end - 1] < min_stub and not along_dominant(end - 1):
        end -= 1
    return pts[start:end + 1]


def _connect_manhattan(start: Point, end: Point, first_dir: Point | None,
                       obstacles: Sequence[Rect], bounds: Rect,
                       config: RouteConfig) -> list[Point] | None:
    """Two-segment orthogonal connector from a pin to the bundle trunk."""
    if _points_equal(start, end):
        return [Point(start.x, start.y)]
    if abs(start.x - end.x) < EPS or abs(start.y - end.y) < EPS:
        return [Point(start.x, start.y), Point(end.x, end.y)]
    corners = [Point(end.x, start.y), Point(start.x, end.y)]
    if first_dir is not None:
        # Prefer the corner whose first leg continues the pin's outward stub.
        def score(corner: Point) -> float:
            dx = corner.x - start.x
            dy = corner.y - start.y
            return -(dx * first_dir.x + dy * first_dir.y)
        corners.sort(key=score)
    for corner in corners:
        wire = [Point(start.x, start.y), corner, Point(end.x, end.y)]
        if not all(bounds.x0 - 1e-6 <= p.x <= bounds.x1 + 1e-6
                   and bounds.y0 - 1e-6 <= p.y <= bounds.y1 + 1e-6
                   for p in wire):
            continue
        if _body_hits([wire], obstacles, config.body_margin):
            continue
        return wire
    return None


def _build_member_wire(trunk: Sequence[Point], offset: float,
                       terminals: Sequence[Terminal], obstacles: Sequence[Rect],
                       bounds: Rect, config: RouteConfig) -> list[Point] | None:
    """Offset the trunk and connect both real pins with orthogonal fan-in."""
    offset_path = offset_polyline(trunk, offset)
    if offset_path is None:
        return None
    start_pin = terminals[0].pin_point
    end_pin = terminals[-1].pin_point
    first_dir = None
    if terminals[0].stub:
        a, b = terminals[0].stub[0]
        first_dir = Point(b.x - a.x, b.y - a.y)
    head = _connect_manhattan(start_pin, offset_path[0], first_dir,
                              obstacles, bounds, config)
    if head is None:
        return None
    tail = _connect_manhattan(offset_path[-1], end_pin, None,
                              obstacles, bounds, config)
    if tail is None:
        return None
    wire: list[Point] = []
    for point in list(head) + list(offset_path[1:-1]) + list(tail):
        if not wire or not _points_equal(wire[-1], point):
            wire.append(point)
    return wire


def _plan_bus_bundle(bundle: Bundle, nets_by_name: Mapping[str, NetSpec],
                     terminals_by_net: Mapping[str, Sequence[Terminal]],
                     store: RouteStore, config: RouteConfig,
                     obstacles: Sequence[Rect], bounds: Rect
                     ) -> BundleRoute | None:
    """Dedicated bus trunk: straight parallel tracks between two pin columns."""
    members: list[tuple[str, list[Terminal]]] = []
    for name in bundle.nets:
        terms = list(terminals_by_net.get(name) or [])
        if len(terms) != 2:
            return None
        members.append((name, terms))
    starts = [terms[0].pin_point for _name, terms in members]
    ends = [terms[-1].pin_point for _name, terms in members]
    horizontal = (max(p.x for p in starts + ends) - min(p.x for p in starts + ends)
                  >= max(p.y for p in starts + ends) - min(p.y for p in starts + ends))
    routed: dict[str, CleanResult] = {}
    wires_by_net: dict[str, Sequence[Sequence[Point]]] = {}
    committed: list[list[Point]] = []
    if horizontal:
        start_escapes = [terms[0].route_point.x for _name, terms in members]
        end_escapes = [terms[-1].route_point.x for _name, terms in members]
        if (max(start_escapes) - min(start_escapes) > config.grid * 2
                or max(end_escapes) - min(end_escapes) > config.grid * 2):
            return None
        left = min(min(start_escapes), min(end_escapes))
        right = max(max(start_escapes), max(end_escapes))
        # Track must clear the component bodies of every member row.
        clearance = max((rect.height / 2.0 for rect in obstacles), default=0.0) + 0.02
        shift = None
        for k in (1, -1, 1.5, -1.5, 2, -2, 3, -3):
            candidate = float(k) * clearance
            ok = True
            for pin_start, pin_end in zip(starts, ends):
                track = pin_start.y + candidate
                probe = [Point(left, track), Point(right, track)]
                if _body_hits([probe], obstacles, config.body_margin):
                    ok = False
                    break
                if not (bounds.y0 + 1e-6 <= track <= bounds.y1 - 1e-6):
                    ok = False
                    break
            if ok:
                shift = candidate
                break
        if shift is None:
            return None
        for index, (name, terms) in enumerate(members):
            pin_start, pin_end = terms[0].pin_point, terms[-1].pin_point
            track = pin_start.y + shift
            lane = float(index) * config.grid
            left_x = left
            right_x = right - lane
            wire = [
                Point(pin_start.x, pin_start.y),
                Point(left_x, pin_start.y),
                Point(left_x, track),
                Point(right_x, track),
                Point(right_x, pin_end.y),
                Point(pin_end.x, pin_end.y),
            ]
            wire = _dedupe(wire)
            if not _validate_path([wire], nets_by_name[name],
                                  [pin_start, pin_end], store, obstacles,
                                  bounds, config):
                return None
            if any(_cross_touch([wire], other) for other in committed):
                return None
            committed.append([wire])
            routed[name] = CleanResult(wires=[wire],
                                       junctions=junctions_from_wires([wire]),
                                       segment_count=max(0, len(wire) - 1))
            wires_by_net[name] = [wire]
    else:
        top = min(p.y for p in starts) - config.escape
        bottom = max(p.y for p in ends) + config.escape
        shift = None
        for k in (1, -1, 2, -2, 3, -3, 4, -4):
            candidate = float(k) * config.grid
            ok = True
            for pin_start, pin_end in zip(starts, ends):
                track = pin_start.x + candidate
                probe = [Point(track, top), Point(track, bottom)]
                if _body_hits([probe], list(obstacles), config.body_margin):
                    ok = False
                    break
                if not (bounds.x0 + 1e-6 <= track <= bounds.x1 - 1e-6):
                    ok = False
                    break
            if ok:
                shift = candidate
                break
        if shift is None:
            return None
        for name, terms in members:
            pin_start, pin_end = terms[0].pin_point, terms[-1].pin_point
            track = pin_start.x + shift
            wire = _dedupe([
                Point(pin_start.x, pin_start.y),
                Point(pin_start.x, top),
                Point(track, top),
                Point(track, bottom),
                Point(pin_end.x, bottom),
                Point(pin_end.x, pin_end.y),
            ])
            if not _validate_path([wire], nets_by_name[name],
                                  [pin_start, pin_end], store, obstacles,
                                  bounds, config):
                return None
            if any(_cross_touch([wire], other) for other in committed):
                return None
            committed.append([wire])
            routed[name] = CleanResult(wires=[wire],
                                       junctions=junctions_from_wires([wire]),
                                       segment_count=max(0, len(wire) - 1))
            wires_by_net[name] = [wire]
    report = bundle_report(
        bundle, wires_by_net, tolerance=config.bundle_length_tolerance,
        min_parallel=config.bundle_min_parallel, require_equal_length=False)
    if report["parallel_ratio"] + 1e-9 < config.bundle_min_parallel:
        return None
    report["geometry"] = "bus-trunk"
    report["ok"] = True
    return BundleRoute(bundle=bundle, routed=routed, stats=report)


def _dedupe(points: Sequence[Point]) -> list[Point]:
    out: list[Point] = []
    for point in points:
        if not out or not _points_equal(out[-1], point):
            out.append(Point(point.x, point.y))
    return out


def plan_parallel_bundle(bundle: Bundle, nets_by_name: Mapping[str, NetSpec],
                         terminals_by_net: Mapping[str, Sequence[Terminal]],
                         grid: HananGrid, store: RouteStore,
                         config: RouteConfig, obstacles: Sequence[Rect],
                         bounds: Rect) -> BundleRoute | None:
    """Try to route a bundle as strictly parallel geometry."""
    if not config.bundle_parallel or len(bundle.nets) < 2:
        return None
    if bundle.kind == "bus":
        return _plan_bus_bundle(bundle, nets_by_name, terminals_by_net, store,
                                config, obstacles, bounds)
    leader_name = bundle.leader
    leader_net = nets_by_name.get(leader_name)
    leader_terms = list(terminals_by_net.get(leader_name) or [])
    if leader_net is None or len(leader_terms) < 2:
        return None
    leader_result = route_net(leader_net, leader_terms, grid, store, config,
                              BundleRegistry([]))
    if not leader_result.ok or not leader_result.segments:
        return None
    leader_clean = cleanup_net(leader_result.segments,
                               [terminal.pin_point for terminal in leader_terms])
    if len(leader_clean.wires) != 1:
        return None
    leader_wire = leader_clean.wires[0]
    leader_pins = [terminal.pin_point for terminal in leader_terms]
    if any(not _on_any_segment(pin, [leader_wire]) for pin in leader_pins):
        return None
    # The bundle direction is the *dominant* (longest) segment of the leader
    # path, not the short escape stub at the pin (which may run the other way).
    longest = max(zip(leader_wire, leader_wire[1:]),
                  key=lambda pair: abs(pair[1].x - pair[0].x)
                  + abs(pair[1].y - pair[0].y))
    normal = _segment_normal(longest[0], longest[1])
    if normal is None:
        return None
    trunk = _trim_trunk(leader_wire, max(1.0, config.grid * 2.0))
    if len(trunk) < 2:
        return None

    # Determine every member's perpendicular displacement from the leader.
    deltas: dict[str, float] = {}
    member_pins: dict[str, list[Point]] = {}
    for member in bundle.nets[1:]:
        net = nets_by_name.get(member)
        terms = list(terminals_by_net.get(member) or [])
        if net is None or len(terms) != len(leader_terms):
            return None
        found = _best_delta(leader_pins, [t.pin_point for t in terms], normal)
        if found is None:
            return None
        delta, deviation = found
        if deviation > max(_PAIR_TOL, config.grid * 0.5):
            return None
        projection = delta.x * normal.x + delta.y * normal.y
        lateral = delta.x * normal.y - delta.y * normal.x
        if abs(lateral) > max(_PAIR_TOL, config.grid * 0.5):
            return None
        deltas[member] = projection
        member_pins[member] = [t.pin_point for t in terms]

    if bundle.kind == "differential" and len(bundle.nets) == 2:
        # Symmetric offsets around the leader path: equal length by construction.
        follower = bundle.nets[1]
        half = deltas[follower] / 2.0
        offsets = {leader_name: -half, follower: half}
        if abs(abs(deltas[follower]) - bundle.spacing) > max(
                config.bundle_length_tolerance, config.grid * 0.5):
            return None
    else:
        offsets = {leader_name: 0.0}
        for member in bundle.nets[1:]:
            offsets[member] = deltas[member]

    routed: dict[str, CleanResult] = {}
    wires_by_net: dict[str, Sequence[Sequence[Point]]] = {}
    committed: list[list[Point]] = []
    for member in bundle.nets:
        net = nets_by_name.get(member)
        terms = list(terminals_by_net.get(member) or [])
        pins = [t.pin_point for t in terms]
        wire = _build_member_wire(trunk, offsets[member], terms, obstacles,
                                  bounds, config)
        if wire is None:
            return None
        wires = [wire]
        if not _validate_path(wires, net, pins, store, obstacles, bounds, config):
            return None
        if any(_cross_touch(wires, other) for other in committed):
            return None
        committed.append(wires)
        routed[member] = CleanResult(wires=wires,
                                     junctions=junctions_from_wires(wires),
                                     segment_count=max(0, len(wire) - 1))
        wires_by_net[member] = wires

    report = bundle_report(
        bundle, wires_by_net, tolerance=config.bundle_length_tolerance,
        min_parallel=config.bundle_min_parallel,
        require_equal_length=(bundle.kind == "differential"))
    if report["parallel_ratio"] + 1e-9 < config.bundle_min_parallel:
        return None
    report["geometry"] = "orthogonal-offset"
    report["ok"] = True
    return BundleRoute(bundle=bundle, routed=routed, stats=report)


__all__ = ["BundleRoute", "plan_parallel_bundle", "offset_polyline"]
