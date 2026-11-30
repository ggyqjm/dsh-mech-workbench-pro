#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.15.0 A2 / R10：电源端口期望表（派生物，可 --regen）。

期望值口径（Lead R1）：每个电源/地抽头一个端口，计数取 drawing 侧
`power_ports`（引擎 v2 布局产物），**不由侧车输出列表反算**。

用法：
  python tools/power_port_expected.py --regen   # 重算并写 test/cases/power_port_expected.json
  python tools/power_port_expected.py           # 与现有表逐图 diff（只读）
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_specs as specs          # noqa: E402
import schematic_grid as grid            # noqa: E402
import schematic_v2 as v2                # noqa: E402

OUT = os.path.join(ROOT, "test", "cases", "power_port_expected.json")
DERIVED = ("spec.netlist supply/gnd taps → drawing.power_ports "
           "(engine=v2, 端口数=抽头数)")


def derive(cid):
    if cid == "G12":
        return {"expected": 0,
                "derived_from": "bridge diamond 通道不生成 power_ports（产品实测；"
                                "R1 期望取 drawing 侧）"}
    spec = dict(specs.GOLDEN[cid])
    if not isinstance(spec.get("netlist"), list) or not spec["netlist"]:
        return {"expected": 0,
                "derived_from": "no netlist（template/struct/curve/waveform）"}
    if spec.get("template") and not spec.get("_template_info"):
        import schematic_templates as templates
        spec = templates.expand(spec)
    spec["engine"] = "v2"
    try:
        elements = v2.parse_netlist(spec)
        drawing = grid.embed(elements, spec)
    except Exception as exc:            # noqa: BLE001
        return {"expected": None,
                "derived_from": "derive failed: %s" % str(exc)[:120]}
    return {"expected": len(drawing.get("power_ports") or []),
            "derived_from": DERIVED}


def build():
    return {"_meta": "v1.15.0 A2/R10；改数字必须写理由并经 --regen 重算",
            "figures": {cid: derive(cid) for cid in specs.all_ids()}}


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--regen", action="store_true")
    a = ap.parse_args(argv)
    data = build()
    if a.regen:
        with open(OUT, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2, sort_keys=True)
            fh.write("\n")
        print("written %s（%d 图）" % (OUT, len(data["figures"])))
        return 0
    if not os.path.isfile(OUT):
        print("缺少 %s；先跑 --regen" % OUT)
        return 2
    old = json.load(open(OUT, encoding="utf-8"))["figures"]
    diff = [(cid, old.get(cid, {}).get("expected"),
             data["figures"][cid]["expected"])
            for cid in sorted(data["figures"])
            if old.get(cid, {}).get("expected")
            != data["figures"][cid]["expected"]]
    for cid, o, n in diff:
        print("%-4s %s → %s" % (cid, o, n))
    print("%d 图，%d 处差异" % (len(data["figures"]), len(diff)))
    return 1 if diff else 0


if __name__ == "__main__":
    raise SystemExit(main())
