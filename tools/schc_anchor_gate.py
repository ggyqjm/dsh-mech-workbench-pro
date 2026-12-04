#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3 canonical symbol gate.

Checks the frozen v3 contract's symbol invariants:
  - Q/M/J/U pins use the measured circuitikz anchors (0.01 cell);
  - gate kinds expose ANSI and IEC variants;
  - dynamic pin symbols declare a dynamic_pins template;
  - the library has at least 200 kinds;
  - every SymbolSpec validates and bbox contains pins/ink.
"""
from __future__ import annotations

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from schc.symbols.spec import load_library, validate_symbol  # noqa: E402

EPS = 0.01
ANCHOR_EXPECT = {
    "Q_npn": ("npn", {"B": (-0.60, 0.0), "C": (0.0, 0.55), "E": (0.0, -0.55)}),
    "Q_pnp": ("pnp", {"B": (-0.60, 0.0), "C": (0.0, -0.55), "E": (0.0, 0.55)}),
    "M_nmos": ("nmos", {"G": (-0.70, 0.0), "D": (0.0, 0.55), "S": (0.0, -0.55)}),
    "M_pmos": ("pmos", {"G": (-0.70, 0.0), "D": (0.0, -0.55), "S": (0.0, 0.55)}),
    "J_njfet": ("njfet", {"G": (-0.70, 0.0), "D": (0.0, 0.55), "S": (0.0, -0.55)}),
    "J_pjfet": ("pjfet", {"G": (-0.70, 0.0), "D": (0.0, -0.55), "S": (0.0, 0.55)}),
    "U": ("op amp", {"in1": (-0.85, 0.35), "in2": (-0.85, -0.35), "out": (0.85, 0.0)}),
}
GATE_KINDS = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER", "TRI", "SCHMITT")
DYNAMIC_KINDS = ("IC", "Block", "HEADER", "R_array", "MIXER_RING")


def _pin_map(spec) -> dict[str, tuple[float, float]]:
    out = {}
    for p in spec.pins:
        at = p.get("at") or [0, 0]
        out[str(p["name"])] = (float(at[0]), float(at[1]))
    return out


def main() -> int:
    lib = load_library(os.path.join(ROOT, "symbols"))
    problems: list[str] = []
    print("symbols:", len(lib))
    if len(lib) < 200:
        problems.append("library has %d kinds, contract requires >=200" % len(lib))

    for kind, (shape, expected) in ANCHOR_EXPECT.items():
        spec = lib.get(kind)
        if spec is None:
            problems.append("%s missing" % kind)
            continue
        pins = _pin_map(spec)
        for name, want in expected.items():
            got = pins.get(name)
            if got is None:
                problems.append("%s missing pin %s" % (kind, name))
            elif abs(got[0] - want[0]) > EPS or abs(got[1] - want[1]) > EPS:
                problems.append("%s.%s at %r != anchor %r (%s)"
                                % (kind, name, got, want, shape))

    for kind in GATE_KINDS:
        spec = lib.get(kind)
        if spec is None:
            problems.append("%s missing" % kind)
            continue
        variants = spec.variants or {}
        if "ansi" not in variants or "iec" not in variants:
            problems.append("%s missing ansi/iec variants: %r" % (kind, sorted(variants)))

    for kind in DYNAMIC_KINDS:
        spec = lib.get(kind)
        if spec is None:
            problems.append("%s missing" % kind)
            continue
        if not getattr(spec, "dynamic_pins", None):
            problems.append("%s missing dynamic_pins" % kind)

    for kind, spec in sorted(lib.items()):
        for err in validate_symbol(spec):
            problems.append(err)
        if abs(spec.bbox_rect.x0 - spec.ink_bbox().x0) > 0.03 or \
           abs(spec.bbox_rect.x1 - spec.ink_bbox().x1) > 0.03:
            # canonical Q/M/J/U body can be smaller than the pin box; only flag
            # when body ink exceeds bbox, not when bbox has lead margin.
            if spec.ink_bbox().x0 < spec.bbox_rect.x0 - 0.03 or \
               spec.ink_bbox().x1 > spec.bbox_rect.x1 + 0.03:
                problems.append("%s body ink outside bbox" % kind)

    print("problems:", len(problems))
    for p in problems:
        print("  -", p)
    print("ANCHOR GATE:", "PASS" if not problems else "FAIL")
    return 0 if not problems else 1


if __name__ == "__main__":
    raise SystemExit(main())