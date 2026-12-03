#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Run the v2 (schc) compiler over the 42 golden specs.

This is an integration harness, not a replacement for the existing gates.
It proves the v2 API can drive the same corpus and exposes the design summary.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "test", "cases"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_specs as specs  # noqa: E402


def run(names: list[str], out_dir: str, engine: str) -> dict:
    import schc.api

    os.makedirs(out_dir, exist_ok=True)
    rows = []
    for name in names:
        spec = dict(specs.GOLDEN[name])
        if not spec.get("netlist"):
            rows.append({"name": name, "status": "skip", "reason": "no netlist"})
            continue
        spec["out"] = os.path.join(out_dir, name + ".png")
        try:
            result = schc.api.render(spec, engine=engine)
            rows.append({"name": name, "status": "ok",
                         "backend": result.get("backend"),
                         "engine": result.get("engine"),
                         "design": result.get("design")})
        except Exception as exc:  # noqa: BLE001
            rows.append({"name": name, "status": "error",
                         "error": "%s: %s" % (type(exc).__name__, exc),
                         "trace": traceback.format_exc()[-1200:]})
    ok = sum(1 for r in rows if r["status"] == "ok")
    skip = sum(1 for r in rows if r["status"] == "skip")
    err = sum(1 for r in rows if r["status"] == "error")
    return {"engine": engine, "ok": ok, "skip": skip, "error": err, "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=os.path.join(ROOT, "test", "out", "schc-golden"))
    parser.add_argument("--engine", default="schc")
    parser.add_argument("--only", nargs="*", default=None)
    parser.add_argument("--json", default="")
    args = parser.parse_args()
    names = args.only or sorted(specs.GOLDEN.keys())
    result = run(names, args.out, args.engine)
    text = json.dumps(result, ensure_ascii=False, indent=2)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            handle.write(text)
    print(text)
    return 0 if result["error"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
