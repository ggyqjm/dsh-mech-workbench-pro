#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — bus / 差分对成束与平行几何校验。

v3 把成束从「A* 软奖励」升级为**真实的平行几何**：

* 识别来源优先级：Sheet 约束（``{"type": "differential"|"bus", ...}``）>
  ``Net.constraints`` 的 ``pair/bus_group`` > ``Net.klass`` + 命名约定；
* :func:`parallel.plan_parallel_bundle` 以束首网为基准路径，把同束成员整体
  平移/偏移成严格平行的折线（间距 = 引脚位移，等长 = 平移保长）；
* 本模块只负责识别、排序、软奖励与**几何度量**（平行覆盖率 / 间距 / 等长
  偏差），几何生成在 :mod:`schc.route.parallel`，保持职责单一。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

from ..geometry import EPS, Point
from .conflicts import RouteStore
from .model import NetSpec

_DIFF_SUFFIX = re.compile(r"^(?P<base>.*?)(?:[ _-]?(?P<pol>[PN]))(?:[+-])?$")
_BUS_INDEX = re.compile(r"^(?P<base>.*?)(?:\[(?P<idx>\d+)\]|_(?P<idxn>\d+))$")


@dataclass
class Bundle:
    """一组按平行几何布线的网络。"""

    name: str
    kind: str  # "differential" | "bus"
    nets: list[str] = field(default_factory=list)
    spacing: float = 0.5
    explicit: bool = False
    constraint: dict[str, Any] = field(default_factory=dict)

    @property
    def leader(self) -> str:
        return self.nets[0] if self.nets else ""

    def members(self) -> list[str]:
        return list(self.nets)

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "kind": self.kind, "nets": list(self.nets),
                "spacing": float(self.spacing), "explicit": bool(self.explicit)}


def _split_diff(name: str) -> tuple[str, str] | None:
    match = _DIFF_SUFFIX.match(name)
    if not match:
        return None
    base = match.group("base").rstrip("_- ")
    if not base:
        return None
    return base, match.group("pol").upper()


def _diff_order(names: Iterable[str]) -> list[str]:
    """P 在前、N 在后；其余保持输入顺序。"""
    p = [n for n in names if _split_diff(n) and _split_diff(n)[1] == "P"]
    n_ = [n for n in names if _split_diff(n) and _split_diff(n)[1] == "N"]
    rest = [n for n in names if n not in p and n not in n_]
    return p + n_ + rest


def _net_constraint(net: NetSpec, *keys: str) -> Any:
    for key in keys:
        if key in net.constraints:
            return net.constraints[key]
    return None


def detect_bundles(nets: Sequence[NetSpec], config: object,
                   constraints: Sequence[dict[str, Any]] = ()) -> list[Bundle]:
    """Detect bundles from explicit Sheet constraints and net metadata.

    ``constraints`` is the Sheet-level route constraint list (contract §5):
    ``{"type": "differential", "nets": [...], "spacing": 0.5}`` or
    ``{"type": "bus", "nets": [...], "spacing": 0.5}``.
    """
    diff_spacing = float(getattr(config, "differential_spacing", 0.5))
    bus_spacing = float(getattr(config, "bus_spacing", 0.5))
    by_name = {str(net.name): net for net in nets}
    bundles: list[Bundle] = []
    claimed: set[str] = set()

    # 1) Explicit Sheet constraints are authoritative.
    for index, raw in enumerate(constraints or ()):
        if not isinstance(raw, dict):
            continue
        kind = str(raw.get("type") or "").strip().lower()
        if kind in ("differential", "diff", "diff_pair", "pair"):
            kind = "differential"
        elif kind in ("bus", "bundle"):
            kind = "bus"
        else:
            continue
        names = [str(n) for n in (raw.get("nets") or raw.get("members") or [])]
        names = [n for n in names if n in by_name]
        if len(names) < 2:
            continue
        if kind == "differential":
            names = _diff_order(names)
            spacing = float(raw.get("spacing", diff_spacing))
        else:
            names = sorted(names)
            spacing = float(raw.get("spacing", bus_spacing))
        bundle = Bundle(name="%s:%d" % ("DIFF" if kind == "differential" else "BUS",
                                        index),
                        kind=kind, nets=names, spacing=spacing,
                        explicit=True, constraint=dict(raw))
        bundles.append(bundle)
        claimed.update(names)

    # 2) Net-level pair/bus_group metadata.
    diff_groups: dict[str, list[str]] = {}
    bus_groups: dict[str, list[str]] = {}
    for net in nets:
        if net.name in claimed:
            continue
        pair = _net_constraint(net, "pair", "diff_pair", "differential")
        if pair is not None and net.klass == "differential":
            diff_groups.setdefault(str(pair), []).append(net.name)
            continue
        group = _net_constraint(net, "bus_group")
        if group is not None and net.klass == "bus":
            bus_groups.setdefault(str(group), []).append(net.name)
    for base, names in sorted(diff_groups.items()):
        ordered = _diff_order(names)
        if len(ordered) >= 2:
            bundles.append(Bundle(name="DIFF:%s" % base, kind="differential",
                                  nets=ordered, spacing=diff_spacing))
            claimed.update(ordered)
    for base, names in sorted(bus_groups.items()):
        if len(names) >= 2:
            bundles.append(Bundle(name="BUS:%s" % base, kind="bus",
                                  nets=sorted(names), spacing=bus_spacing))
            claimed.update(names)

    # 3) Net-class + naming convention fallback.
    diff_by_base: dict[str, dict[str, str]] = {}
    bus_by_base: dict[str, list[str]] = {}
    for net in nets:
        if net.name in claimed:
            continue
        if net.klass == "differential":
            split = _split_diff(net.name)
            if split is not None:
                diff_by_base.setdefault(split[0], {})[split[1]] = net.name
        elif net.klass == "bus":
            match = _BUS_INDEX.match(net.name)
            bus_by_base.setdefault(match.group("base") if match else net.name,
                                   []).append(net.name)
    for base, members in sorted(diff_by_base.items()):
        ordered = _diff_order(members.values())
        if len(ordered) >= 2:
            bundles.append(Bundle(name="DIFF:%s" % base, kind="differential",
                                  nets=ordered, spacing=diff_spacing))
            claimed.update(ordered)
    for base, names in sorted(bus_by_base.items()):
        if len(names) >= 2:
            bundles.append(Bundle(name="BUS:%s" % base, kind="bus",
                                  nets=sorted(names), spacing=bus_spacing))
            claimed.update(names)
    return bundles


class BundleRegistry:
    """Lookup + soft attraction reward for bundle members."""

    def __init__(self, bundles: Sequence[Bundle]) -> None:
        self._bundles = list(bundles)
        self._bundle_of: dict[str, Bundle] = {}
        self._order: dict[str, int] = {}
        self._leader: dict[str, str] = {}
        for index, bundle in enumerate(self._bundles):
            for position, net in enumerate(bundle.nets):
                self._bundle_of[net] = bundle
                self._order[net] = index
                if position == 0:
                    self._leader[net] = net

    @property
    def bundles(self) -> list[Bundle]:
        return list(self._bundles)

    def bundle_of(self, net: str) -> Bundle | None:
        return self._bundle_of.get(net)

    def is_leader(self, net: str) -> bool:
        return net in self._leader

    def sort_key(self, net: str) -> int:
        return self._order.get(net, 10_000)

    def reward(self, net: str, a: Point, b: Point, grid_step: float,
               store: RouteStore, discount: float) -> float:
        """Soft reward for running parallel to an already-routed bundle mate."""
        bundle = self._bundle_of.get(net)
        if bundle is None or discount <= 0.0:
            return 0.0
        spacing = bundle.spacing
        tolerance = max(0.26, grid_step * 0.5)
        length = abs(a.x - b.x) + abs(a.y - b.y)
        if length <= EPS:
            return 0.0
        horizontal = abs(a.y - b.y) < EPS
        reward = 0.0
        for mate in bundle.nets:
            if mate == net:
                continue
            for segment in store.segments_of(mate):
                if horizontal and segment.horizontal:
                    distance = abs(a.y - segment.a.y)
                    if abs(distance - spacing) <= tolerance:
                        overlap = min(max(a.x, b.x), segment.x1) - max(min(a.x, b.x),
                                                                      segment.x0)
                        if overlap > EPS:
                            reward += discount * min(length, overlap)
                elif not horizontal and segment.vertical:
                    distance = abs(a.x - segment.a.x)
                    if abs(distance - spacing) <= tolerance:
                        overlap = min(max(a.y, b.y), segment.y1) - max(min(a.y, b.y),
                                                                      segment.y0)
                        if overlap > EPS:
                            reward += discount * min(length, overlap)
        return min(reward, discount * length)


# ---------------------------------------------------------------------------
# 几何度量（供布线器与探针共用的唯一实现）
# ---------------------------------------------------------------------------
def wire_segments(wires: Sequence[Sequence[Point]]
                  ) -> list[tuple[Point, Point]]:
    out: list[tuple[Point, Point]] = []
    for wire in wires:
        for a, b in zip(wire, wire[1:]):
            if abs(a.x - b.x) > EPS or abs(a.y - b.y) > EPS:
                out.append((a, b))
    return out


def wire_length(wires: Sequence[Sequence[Point]]) -> float:
    return sum(abs(a.x - b.x) + abs(a.y - b.y)
               for a, b in wire_segments(wires))


def _axis(segment: tuple[Point, Point]) -> str | None:
    a, b = segment
    if abs(a.y - b.y) < EPS:
        return "h"
    if abs(a.x - b.x) < EPS:
        return "v"
    return None


def _projection(segment: tuple[Point, Point], axis: str) -> tuple[float, float]:
    a, b = segment
    return (min(a.x, b.x), max(a.x, b.x)) if axis == "h" else (min(a.y, b.y), max(a.y, b.y))


def _level(segment: tuple[Point, Point], axis: str) -> float:
    return segment[0].y if axis == "h" else segment[0].x


def spacing_report(a_wires: Sequence[Sequence[Point]],
                   b_wires: Sequence[Sequence[Point]],
                   spacing: float | None = 0.5, tol: float = 0.05,
                   min_run: float = 0.4) -> dict[str, Any]:
    """Measure how much of net A runs parallel to net B.

    When ``spacing`` is ``None`` the median centre-line distance between the
    two nets is measured first and reported back.  ``parallel_ratio`` is the
    length-weighted fraction of A covered by same-axis runs at that spacing.
    Runs shorter than ``min_run`` (fan-in/out stubs at the pins) are excluded:
    they are not part of the parallel trunk and would unfairly dilute the
    coverage metric.
    """
    def _long(wires: Sequence[Sequence[Point]]) -> list[tuple[Point, Point]]:
        out = []
        for a, b in wire_segments(wires):
            if abs(b.x - a.x) + abs(b.y - a.y) >= min_run - EPS:
                out.append((a, b))
        return out

    seg_a = _long(a_wires)
    seg_b = _long(b_wires)
    total = sum(abs(b.x - a.x) + abs(b.y - a.y) for a, b in seg_a)
    candidates: list[tuple[float, float, str]] = []  # (level_distance, overlap, axis)
    for sa in seg_a:
        axis = _axis(sa)
        if axis is None:
            continue
        lo_a, hi_a = _projection(sa, axis)
        level_a = _level(sa, axis)
        for sb in seg_b:
            if _axis(sb) != axis:
                continue
            lo_b, hi_b = _projection(sb, axis)
            overlap = min(hi_a, hi_b) - max(lo_a, lo_b)
            if overlap <= EPS:
                continue
            candidates.append((abs(_level(sb, axis) - level_a), overlap, axis))
    measured = spacing
    if measured is None:
        if not candidates:
            return {"parallel_ratio": 0.0, "spacing": None,
                    "median_spacing_error": None, "matched_pairs": 0,
                    "pairs": []}
        values = sorted(distance for distance, _overlap, _axis_name in candidates)
        # Overlap-weighted median: use the distance covering the middle of
        # the total overlap length.  Simple and deterministic.
        total_overlap = sum(overlap for _distance, overlap, _axis_name in candidates)
        running = 0.0
        measured = values[-1]
        for distance, overlap, _axis_name in sorted(candidates):
            running += overlap
            if running >= total_overlap / 2.0:
                measured = distance
                break
    matched = 0.0
    errors: list[float] = []
    pairs: list[dict[str, Any]] = []
    for distance, overlap, axis_name in candidates:
        if abs(distance - float(measured)) <= tol + EPS:
            matched += overlap
            errors.append(abs(distance - float(measured)))
            pairs.append({"axis": axis_name, "overlap": round(overlap, 6),
                          "spacing": round(distance, 6)})
    ratio = matched / total if total > EPS else 0.0
    median_error = sorted(errors)[len(errors) // 2] if errors else None
    return {"parallel_ratio": round(min(1.0, ratio), 6),
            "spacing": round(float(measured), 6) if measured is not None else None,
            "median_spacing_error": (round(median_error, 6)
                                     if median_error is not None else None),
            "matched_pairs": len(pairs), "pairs": pairs}


def bundle_report(bundle: Bundle,
                  wires_by_net: dict[str, Sequence[Sequence[Point]]],
                  tolerance: float = 0.05,
                  min_parallel: float = 0.6,
                  require_equal_length: bool = True) -> dict[str, Any]:
    """Quality report for one bundle: spacing, parallel coverage, length skew."""
    present = [name for name in bundle.nets if wires_by_net.get(name)]
    lengths = {name: round(wire_length(wires_by_net[name]), 6) for name in present}
    reports: list[dict[str, Any]] = []
    ratios: list[float] = []
    measured_spacings: list[float] = []
    for left, right in zip(present, present[1:]):
        report = spacing_report(
            wires_by_net[left], wires_by_net[right],
            bundle.spacing if bundle.explicit else None, tolerance)
        reports.append({"a": left, "b": right, **report})
        ratios.append(float(report["parallel_ratio"]))
        if report.get("spacing") is not None:
            measured_spacings.append(float(report["spacing"]))
    skew = (max(lengths.values()) - min(lengths.values())) if lengths else 0.0
    spacing_consistent = True
    if len(measured_spacings) >= 2:
        spacing_consistent = (max(measured_spacings) - min(measured_spacings)
                              <= tolerance + EPS)
    if bundle.explicit and measured_spacings:
        spacing_consistent = spacing_consistent and all(
            abs(value - bundle.spacing) <= tolerance + EPS
            for value in measured_spacings)
    ok = (len(present) == len(bundle.nets) and bool(ratios)
          and min(ratios) + 1e-9 >= min_parallel
          and (not require_equal_length or skew <= tolerance)
          and spacing_consistent)
    return {
        "name": bundle.name, "kind": bundle.kind, "nets": list(bundle.nets),
        "spacing": float(bundle.spacing),
        "measured_spacing": (round(sum(measured_spacings) / len(measured_spacings), 6)
                             if measured_spacings else None),
        "lengths": lengths,
        "length_skew": round(skew, 6),
        "parallel_ratio": round(min(ratios), 6) if ratios else 0.0,
        "spacing_consistent": bool(spacing_consistent),
        "pairs": reports, "ok": bool(ok),
    }


__all__ = ["Bundle", "BundleRegistry", "detect_bundles", "spacing_report",
           "bundle_report", "wire_segments", "wire_length"]
