#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 smoke: SymbolSpec library + native IR pipeline.

This is intentionally a small, fast product-path check.  The full v2
acceptance remains `tools/schc_gate.py`.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(ROOT, "scripts"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from schc.api import render  # noqa: E402
from schc.symbols import LIBRARY_DIR, load_library  # noqa: E402

CASES = 0
FAILURES = []


def check(name, cond, note=""):
    global CASES
    CASES += 1
    print("%-4s %-62s %s" % ("PASS" if cond else "FAIL", name, str(note)[:100]))
    if not cond:
        FAILURES.append(name)


def main() -> int:
    registry = load_library(LIBRARY_DIR)
    check("symbol library >=200 kinds", len(registry) >= 200, len(registry))
    check("R symbol pins", [p["name"] for p in registry["R"].pins] == ["1", "2"])
    spec = {
        "engine": "schc-native", "size_cm": 9,
        "netlist": [
            {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 12},
            {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "1k"},
            {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": "1k"},
        ],
        "ground": "0",
    }
    with tempfile.TemporaryDirectory(prefix="schc_v2_") as tmp:
        spec["out"] = os.path.join(tmp, "divider.png")
        result = render(spec, engine="schc-native")
        check("native render ok", bool(result.get("ok")), result.get("backend"))
        check("native tikz backend", result.get("backend") == "schc-tikz")
        check("native png exists", os.path.isfile(str(result.get("png") or "")))
        check("native sidecar exists", os.path.isfile(str(result.get("geom") or "")))
        rep = result.get("report") or {}
        check("native ERC pass", rep.get("erc", {}).get("status") == "pass", rep.get("erc", {}).get("status"))
        check("native DRC pass", rep.get("drc", {}).get("status") == "pass", rep.get("drc", {}).get("status"))
        stats = result.get("label_stats") or {}
        check("native label overlap=0", stats.get("overlap") == 0, stats.get("overlap"))
        check("native label-on-wire=0", stats.get("on_wire") == 0, stats.get("on_wire"))
    print("== schc v2 smoke: %d checks, %d failure(s) ==" % (CASES, len(FAILURES)))
    return 0 if not FAILURES else 1


if __name__ == "__main__":
    raise SystemExit(main())
