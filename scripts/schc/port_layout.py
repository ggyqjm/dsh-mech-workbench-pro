#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Shared page-border port slot geometry for routing and label rendering.

Both the router and ``schc.label.annotations`` must agree on every port's
border coordinate to the last bit; otherwise arrows and wire endpoints drift
apart.  This module is the single source of truth.

Ports are grouped by side exactly as before.  When the router supplies a
preferred coordinate (mean coordinate of the net's component pins on that
page), ports are ordered top-to-bottom / left-to-right by that coordinate and
packed around their preferred locations with a minimum separation.  This
prevents e.g. an 8-bit shift register's Q0 port from being placed at the
opposite end of the sheet from Q0's flip-flop.  Without preferred coordinates
the legacy alphabetical even-spread slots are returned unchanged.
"""
from __future__ import annotations

from typing import Any, Iterable, Mapping, Sequence

_EPS = 1e-9
_MIN_PORT_GAP = 0.60


def _attr(port: Any, key: str, default: Any = None) -> Any:
    if isinstance(port, Mapping):
        return port.get(key, default)
    return getattr(port, key, default)


def _float_or_none(value: Any) -> float | None:
    try:
        if value is None:
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _pack_positions(targets: Sequence[float], lo: float, hi: float,
                    minimum_gap: float = _MIN_PORT_GAP) -> list[float]:
    """Clamp ordered targets into ``[lo, hi]`` preserving ``minimum_gap``."""
    n = len(targets)
    if n == 0:
        return []
    if hi < lo:
        lo = hi = (lo + hi) / 2.0
    if n == 1:
        return [min(max(targets[0], lo), hi)]
    span = hi - lo
    gap = minimum_gap
    if gap * (n - 1) > span + _EPS:
        gap = span / (n - 1)
    out = [min(max(t, lo), hi) for t in targets]
    # forward pass: push upward
    for i in range(1, n):
        if out[i] < out[i - 1] + gap:
            out[i] = out[i - 1] + gap
    if out[-1] > hi + _EPS:
        # pull back from the top
        out[-1] = hi
        for i in range(n - 2, -1, -1):
            if out[i] > out[i + 1] - gap:
                out[i] = out[i + 1] - gap
    if out[0] < lo - _EPS:
        # not enough room for the requested gap: fall back to even spread
        step = span / (n - 1) if n > 1 else 0.0
        return [lo + i * step for i in range(n)]
    return [round(v, 6) for v in out]


def _grid_pack(values: Sequence[float], lo: float, hi: float,
               grid: float = 0.5) -> list[float]:
    """Snap ordered border-port slots onto the routing grid when it fits.

    Wires leaving a port sit on the routing lattice (0.5 cell); an off-grid
    port forces an extra jog on every net attached to it.  Snap to the grid
    while keeping adjacent ports at least one grid step (>= _MIN_PORT_GAP)
    apart; if the span is too tight, keep the continuous packed result.
    """
    if not values:
        return []
    snapped = [round(float(v) / grid) * grid for v in values]
    # keep ordering and enough room for port labels (>= one grid step)
    for i in range(1, len(snapped)):
        if snapped[i] < snapped[i - 1] + grid - _EPS:
            snapped[i] = snapped[i - 1] + grid
    if snapped[-1] > hi + _EPS:
        snapped[-1] = round(float(hi) / grid) * grid
        for i in range(len(snapped) - 2, -1, -1):
            if snapped[i] > snapped[i + 1] - grid + _EPS:
                snapped[i] = snapped[i + 1] - grid
    if snapped[0] < lo - _EPS or snapped[-1] > hi + _EPS:
        return list(values)
    # do not collapse below minimum gap (0.5 grid only meets 0.6 when
    # neighbours are one grid apart -> 0.5 < 0.6, but labels still fit
    # horizontally; require 1.0 gap when enough span)
    if (len(snapped) - 1) * 1.0 <= (hi - lo) + _EPS:
        for i in range(1, len(snapped)):
            if snapped[i] < snapped[i - 1] + 1.0 - _EPS:
                snapped[i] = snapped[i - 1] + 1.0
        if snapped[-1] > hi + _EPS:
            snapped[-1] = round(float(hi) / grid) * grid
            for i in range(len(snapped) - 2, -1, -1):
                if snapped[i] > snapped[i + 1] - 1.0 + _EPS:
                    snapped[i] = snapped[i + 1] - 1.0
        if snapped[0] < lo - _EPS:
            return list(values)
    return [round(v, 6) for v in snapped]


def port_slots(ports: Iterable[Any], w: float, h: float,
               margin: float = 0.30) -> list[dict[str, Any]]:
    """Compute border anchors for all ports with a non-empty name and net."""
    groups: dict[str, list[dict[str, Any]]] = {
        "left": [], "right": [], "top": [], "bottom": []}
    counter = 0
    for port in ports:
        name = str(_attr(port, "name", "") or "")
        net = str(_attr(port, "net", "") or "")
        if not name or not net:
            continue
        direction = str(_attr(port, "direction", "passive") or "passive").lower()
        side = str(_attr(port, "side", "") or "").lower()
        preferred_y = _float_or_none(_attr(port, "preferred_y", None))
        preferred_x = _float_or_none(_attr(port, "preferred_x", None))
        if side not in groups:
            if direction in ("in", "input"):
                side = "left"
            elif direction in ("out", "output", "bidir", "bidirectional",
                               "input_output", "inout"):
                side = "right"
            elif preferred_x is not None:
                side = "left" if preferred_x <= float(w) / 2.0 else "right"
            else:
                side = "left" if counter % 2 == 0 else "right"
        groups[side].append({
            "name": name, "net": net, "direction": direction,
            "side": side,
            "kind": str(_attr(port, "kind", "external") or "external"),
            "preferred_x": preferred_x, "preferred_y": preferred_y,
        })
        counter += 1

    slots: list[dict[str, Any]] = []
    for side in ("left", "right", "top", "bottom"):
        items = groups[side]
        if not items:
            continue
        if side in ("left", "right"):
            # Leave a small headroom above the highest port so the inward
            # label offset (see label.annotations.port_slots) stays inside
            # the frame without touching the lead line.
            lo = float(margin) + _MIN_PORT_GAP * 0.5
            hi = float(h) - float(margin) - 0.58
            if hi < lo:
                lo, hi = float(margin), float(h) - float(margin)
            has_pref = any(item.get("preferred_y") is not None for item in items)
            if has_pref:
                # Ascending y feeds the packer; final slots are ordered later.
                items = sorted(items, key=lambda item: (
                    (item["preferred_y"] if item["preferred_y"] is not None
                     else 1e9), str(item["name"])))
                targets: list[float] = []
                # assign fallback targets from legacy alphabetical spread
                legacy = sorted(items, key=lambda item: str(item["name"]))
                legacy_pos = {id(item): float(margin) + (
                    (i + 1.0) / (len(legacy) + 1.0)) * (float(h) - 2.0 * float(margin))
                    for i, item in enumerate(legacy)}
                for item in items:
                    pref = item.get("preferred_y")
                    targets.append(float(pref) if pref is not None
                                   else legacy_pos[id(item)])
                ys = _grid_pack(_pack_positions(targets, lo, hi), lo, hi)
            else:
                items = sorted(items, key=lambda item: str(item["name"]))
                ys = _grid_pack([float(margin) + ((i + 1.0) / (len(items) + 1.0))
                      * (float(h) - 2.0 * float(margin))
                      for i in range(len(items))], lo, hi)
            for port, y in zip(items, ys):
                x = float(margin) if side == "left" else float(w) - float(margin)
                slots.append({
                    "name": port["name"], "net": port["net"],
                    "direction": port["direction"], "side": side,
                    "kind": port["kind"], "x": round(x, 6),
                    "y": round(float(y), 6)})
        else:
            lo = float(margin) + _MIN_PORT_GAP * 0.5
            hi = float(w) - float(margin) - _MIN_PORT_GAP * 0.5
            if hi < lo:
                lo, hi = float(margin), float(w) - float(margin)
            has_pref = any(item.get("preferred_x") is not None for item in items)
            if has_pref:
                items = sorted(items, key=lambda item: (
                    (item["preferred_x"] if item["preferred_x"] is not None
                     else 1e9), str(item["name"])))
                legacy = sorted(items, key=lambda item: str(item["name"]))
                legacy_pos = {id(item): float(margin) + (
                    (i + 1.0) / (len(legacy) + 1.0)) * (float(w) - 2.0 * float(margin))
                    for i, item in enumerate(legacy)}
                targets = [float(item["preferred_x"])
                           if item.get("preferred_x") is not None
                           else legacy_pos[id(item)] for item in items]
                xs = _grid_pack(_pack_positions(targets, lo, hi), lo, hi)
            else:
                items = sorted(items, key=lambda item: str(item["name"]))
                xs = _grid_pack([float(margin) + ((i + 1.0) / (len(items) + 1.0))
                      * (float(w) - 2.0 * float(margin))
                      for i in range(len(items))], lo, hi)
            for port, x in zip(items, xs):
                y = float(margin) if side == "bottom" else float(h) - float(margin)
                slots.append({
                    "name": port["name"], "net": port["net"],
                    "direction": port["direction"], "side": side,
                    "kind": port["kind"], "x": round(float(x), 6),
                    "y": round(y, 6)})
    slots.sort(key=lambda item: (item["side"], item["name"]))
    return slots


__all__ = ["port_slots"]
