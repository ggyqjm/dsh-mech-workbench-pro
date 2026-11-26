#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.14.0 S5.3b：真实产物短路扫描（不是合成 fixture）。

    python tools/oracle_short_sweep.py [--dir test/out/schematic/v2-progress]

对 sch_render_golden 落盘的 42 张产物（SVG + spec + geom sidecar）逐张跑
schematic_oracle.compare，只取 **short** 类失配：
  * I16 异网导线压在他人引脚上（正交 ≤0.02 格）；
  * 同一走线分量里出现 ≥2 个网表节点（并分量）；
  * 端口零长连接 / 异网引脚 <0.02 格。

任一张命中即红并点名；全 0 才 PASS。缺产物按红计（不许静默跳过）。
"""
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_oracle as so  # noqa: E402
import schematic_specs as specs  # noqa: E402

DEFAULT_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")


def sweep(out_dir=DEFAULT_DIR, ids=None):
    ids = ids or specs.all_ids()
    reds = []
    for gid in ids:
        # 结构/曲线/波形图不走网表预言机，也不写 sidecar（sch_render_golden
        # 用模板自检）；它们没有"走线短路"语义，不属本扫描范围。
        if any(key in specs.GOLDEN[gid] for key in ("struct", "curve",
                                                   "waveform")):
            continue
        svg_path = os.path.join(out_dir, gid + ".svg")
        geom_path = os.path.join(out_dir, gid + ".geom.json")
        spec_path = os.path.join(out_dir, gid + ".spec.json")
        missing = [os.path.basename(p) for p in
                   (svg_path, geom_path, spec_path) if not os.path.isfile(p)]
        if missing:
            reds.append((gid, ["缺产物：%s" % "、".join(missing)]))
            continue
        with open(spec_path, "r", encoding="utf-8") as handle:
            spec = json.load(handle)
        with open(geom_path, "r", encoding="utf-8") as handle:
            geometry = json.load(handle)
        svg_data = so.parse_svg(svg_path)
        report = so.compare(spec, svg_data, geometry)
        hits = ["%s %s" % (m.get("id") or "-", m.get("detail"))
                for m in report["mismatch"] if m.get("kind") == "short"]
        for ov in so.trunk_overlaps(geometry):
            hits.append(
                "I21 异网干道重叠：net %s × net %s %s=%s 格，重叠 %.3f 格（%s~%s）"
                % (ov["nets"][0], ov["nets"][1], ov["orient"], ov["coord"],
                   ov["overlap"], ov["span"][0], ov["span"][1]))
        for oc in so.over_cover(geometry):
            hits.append(
                "I22 重复描线：net %s %s=%s，%d 段多出 %.3f 格"
                % (oc["net"], oc["orient"], oc["coord"],
                   oc["segments"], oc["extra"]))
        if hits:
            reds.append((gid, hits))
    return reds


def main(argv):
    out_dir = DEFAULT_DIR
    for idx, token in enumerate(argv):
        if token == "--dir" and idx + 1 < len(argv):
            out_dir = argv[idx + 1]
    reds = sweep(out_dir)
    total = len([gid for gid in specs.all_ids()
                 if not any(key in specs.GOLDEN[gid]
                            for key in ("struct", "curve", "waveform"))])
    if reds:
        print("== SHORT-SWEEP: FAIL（%d/%d 张红）==" % (len(reds), total))
        for gid, hits in reds:
            print("  [%s]" % gid)
            for hit in hits:
                print("     -", hit)
        return 1
    print("== SHORT-SWEEP: PASS（%d 张 0 短路 / 0 I16）==" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
