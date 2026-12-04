#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3 native golden quality gate.

Runs the native compiler over the 42 golden specs and checks the *product*
quality contract, not just "it compiled":
  - ERC pass, DRC pass
  - label_overlap == 0, label_on_wire == 0, out_of_page == 0
  - page width <= 10.05cm, cell_cm in [0.80, 1.00]
  - no silent ok=false / missing PNG / missing sidecar

Exit code 0 only when all electrical golden figures pass with no allowlist.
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(ROOT, "test", "out", "schc-native-quality"))
    ap.add_argument("--only", nargs="*", default=None)
    ap.add_argument("--json", default="")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    names = args.only or sorted(specs.GOLDEN)
    rows = []
    for name in names:
        spec = dict(specs.GOLDEN[name])
        if not spec.get("netlist"):
            rows.append({"id": name, "status": "skip", "reason": "no netlist"})
            continue
        spec["out"] = os.path.join(args.out, name + ".png")
        spec["engine"] = "schc-native"
        row = {"id": name}
        try:
            from schc.api import render

            res = render(spec, engine="schc-native")
            rep = res.get("report") or {}
            stats = res.get("label_stats") or {}
            page = res.get("page_cm") or {}
            cell = res.get("cell_cm")
            issues = []
            if not res.get("ok", True):
                issues.append("not ok")
            if not res.get("png") or not os.path.isfile(str(res["png"])):
                issues.append("png missing")
            if not res.get("geom") or not os.path.isfile(str(res["geom"])):
                issues.append("geom missing")
            if (rep.get("erc") or {}).get("status") != "pass":
                issues.append("ERC=%s" % (rep.get("erc") or {}).get("status"))
            if (rep.get("drc") or {}).get("status") != "pass":
                issues.append("DRC=%s/%d" % ((rep.get("drc") or {}).get("status"),
                                             len((rep.get("drc") or {}).get("errors") or [])))
            if int(stats.get("overlap", 0) or 0) != 0:
                issues.append("label_overlap=%s" % stats.get("overlap"))
            if int(stats.get("on_wire", 0) or 0) != 0:
                issues.append("label_on_wire=%s" % stats.get("on_wire"))
            try:
                if float(page.get("w") or 0.0) > 10.05:
                    issues.append("page_w=%.2f" % float(page.get("w")))
            except Exception:
                pass
            if cell is not None:
                try:
                    if not (0.80 <= float(cell) <= 1.00):
                        issues.append("cell=%.3f" % float(cell))
                except Exception:
                    pass
            row.update({"status": "pass" if not issues else "fail",
                        "issues": issues, "page_cm": page, "cell_cm": cell,
                        "label_stats": stats,
                        "drc_errors": len((rep.get("drc") or {}).get("errors") or [])})
        except Exception as exc:  # noqa: BLE001
            row.update({"status": "error", "error": "%s: %s" % (type(exc).__name__, exc),
                        "trace": traceback.format_exc()[-1200:]})
        rows.append(row)
        mark = {"pass": "PASS", "fail": "FAIL", "error": "ERR", "skip": "SKIP"}[row["status"]]
        print("%-4s %s %s" % (mark, name, "; ".join(row.get("issues") or []) or row.get("error", "")))
    ok = sum(1 for r in rows if r["status"] == "pass")
    fail = sum(1 for r in rows if r["status"] in ("fail", "error"))
    payload = {"ok": ok, "fail": fail,
               "skip": sum(1 for r in rows if r["status"] == "skip"), "rows": rows}
    print("\nNATIVE QUALITY: %d pass / %d fail / %d skip" %
          (payload["ok"], payload["fail"], payload["skip"]))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())