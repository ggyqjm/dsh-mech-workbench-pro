#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — bus / 差分对成束。

成束是**软约束**：同组网络按成员顺序连续布线，后布成员在 A* 代价里获得
「与已布成员保持 ``spacing`` 的平行走廊」折扣，从而自然贴合成束；但不会
为了贴束牺牲布通率或穿过器件本体。

支持两种识别方式：

* ``Net.klass == "differential"`` 且网名以 ``+/-``、``_P/_N``、``P/N`` 结尾；
* ``Net.klass == "bus"``，优先按 ``constraints["bus_group"]`` 分组，否则按
  ``NAME[0]`` 形式的前缀分组。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Sequence

from ..geometry import EPS, Point
from .conflicts import RouteStore
from .model import NetSpec

_DIFF_RE = re.compile(r"^(.*?)([+_-]?)([PNpn])$")
_BUS_RE = re.compile(r"^(.*?)\[\d+\]$")


@dataclass
class Bundle:
    """A group of nets routed as a bundle."""

    name: str
    kind: str  # "differential" | "bus"
    nets: list[str] = field(default_factory=list)
    spacing: float = 0.5


def _split_diff(name: str) -> tuple[str, str] | None:
    match = _DIFF_RE.match(name)
    if not match:
        return None
    base = match.group(1).rstrip("_-")
    if not base:
        return None
    polarity = match.group(3).upper()
    return base, polarity


def detect_bundles(nets: Sequence[NetSpec], config: object) -> list[Bundle]:
    """Detect differential pairs and bus groups from the design."""
    diff_spacing = float(getattr(config, "differential_spacing", 0.5))
    bus_spacing = float(getattr(config, "bus_spacing", 0.5))

    diff_groups: dict[str, dict[str, str]] = {}
    for net in nets:
        if net.klass != "differential":
            continue
        split = _split_diff(net.name)
        if split is None:
            continue
        base, polarity = split
        diff_groups.setdefault(base, {})[polarity] = net.name

    bundles: list[Bundle] = []
    for base, members in diff_groups.items():
        ordered: list[str] = []
        if "P" in members:
            ordered.append(members["P"])
        if "N" in members:
            ordered.append(members["N"])
        if len(ordered) >= 2:
            bundles.append(Bundle(name="DIFF:%s" % base, kind="differential",
                                  nets=ordered, spacing=diff_spacing))

    bus_groups: dict[str, list[str]] = {}
    for net in nets:
        if net.klass != "bus":
            continue
        group = net.constraints.get("bus_group")
        if group is not None:
            key = "BUS:%s" % group
        else:
            match = _BUS_RE.match(net.name)
            key = "BUS:%s" % (match.group(1) if match else net.name)
        bus_groups.setdefault(key, []).append(net.name)
    for key, names in bus_groups.items():
        if len(names) >= 2:
            bundles.append(Bundle(name=key, kind="bus", nets=list(names),
                                  spacing=bus_spacing))
    return bundles


class BundleRegistry:
    """Lookup + soft attraction reward for bundle members."""

    def __init__(self, bundles: Sequence[Bundle]) -> None:
        self._bundle_of: dict[str, Bundle] = {}
        self._order: dict[str, int] = {}
        for index, bundle in enumerate(bundles):
            for net in bundle.nets:
                self._bundle_of[net] = bundle
                self._order[net] = index

    def bundle_of(self, net: str) -> Bundle | None:
        return self._bundle_of.get(net)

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


__all__ = ["Bundle", "BundleRegistry", "detect_bundles"]
