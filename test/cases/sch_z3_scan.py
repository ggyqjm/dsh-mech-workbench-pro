#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z3：34 张逐张度量（oracle / geom 5 条 / 标注归属）+ 4 张联图。

测量对象 = B21-5 已签字的产物（test/out/schematic-tikz/gscan_<id>/ 的 tex/svg/png），
不重新编译——量的是签字的那张图。输出：
  test/out/b21/z3-scan.json          每张的机判度量
  test/out/b21/sheet-1..4.png        4 张联图（每张 8-9 格，带图名）
"""
import json
import os
import re
import sys

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
SCAN_BASE = os.path.join(ROOT, "test", "out", "schematic-tikz")
OUT_JSON = os.path.join(ROOT, "test", "out", "b21", "z3-scan.json")
SHEET_DIR = os.path.join(ROOT, "test", "out", "b21")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_specs as specs        # noqa: E402
import schematic_v2 as v2              # noqa: E402
import schematic_grid as grid          # noqa: E402
import schematic_labels as labels_layer  # noqa: E402
import schematic_oracle as oracle      # noqa: E402
import tikz_cases as tc                # noqa: E402
from tikz_emit import emit_tikz        # noqa: E402
from tikz_geom_cases import (_wire_segments, check_diagonal,          # noqa: E402
                             check_wire_through_body, check_label_on_border,
                             check_label_overlap)

IDS = ["G%d" % i for i in range(1, 27)] + ["L%d" % i for i in range(1, 6)] + \
      ["F%d" % i for i in range(1, 4)]
SCALE_RE = re.compile(r"\\scalebox\{([\d.]+)\}")


def measure_one(cid):
    spec = specs.with_out(specs.GOLDEN[cid], os.path.join(SCAN_BASE, "gscan_" + cid,
                                                          "z3.png"))
    elements = v2.parse_netlist(spec)
    bridge = "diamond" if cid == "G12" else None
    drawing = grid.embed(elements, spec, pitch=2.0, bridge_style=bridge)
    tex_now = emit_tikz(drawing, spec)   # 只用于校验与签字产物同源
    art_dir = os.path.join(SCAN_BASE, "gscan_" + cid)
    tex_path = os.path.join(art_dir, "gscan_%s.tex" % cid)
    svg_path = os.path.join(art_dir, "gscan_%s.svg" % cid)
    text_svg_path = os.path.join(art_dir, "gscan_%s.text.svg" % cid)
    png_path = os.path.join(art_dir, "gscan_%s.png" % cid)
    with open(tex_path, encoding="utf-8") as fh:
        tex_art = fh.read()
    # 同源校验：现链路 emit 与签字 tex 只允许 scalebox 数字以外的行完全一致
    def _strip(t):
        return re.sub(r"\\scalebox\{[\d.]+\}", "SCALE", t)
    same_source = _strip(tex_now) == _strip(tex_art)
    scale = float(SCALE_RE.search(tex_art).group(1))
    svg_data = oracle.parse_svg(svg_path)
    td = tc.parse_tex(tex_art)
    sidecar, note = tc.build_sidecar(drawing, td, svg_data, scale)
    row = {"id": cid, "elements": len(elements), "same_source": same_source}
    if sidecar is None:
        row["oracle"] = {"ok": False, "note": note}
        row["geom"] = {"ok": False, "note": note}
        return row
    orc = oracle.compare(spec, svg_data, sidecar)
    mism = orc.get("mismatch") or []
    row["oracle"] = {"ok": bool(orc.get("ok")),
                     "n_mismatch": len(mism),
                     "kinds": sorted({m.get("kind") for m in mism})[:4]}
    wires = _wire_segments(svg_data, sidecar)
    labels = tc.extract_text_labels(text_svg_path)
    diag = check_diagonal(wires)
    wbody = check_wire_through_body(wires, sidecar)
    lborder = check_label_on_border(labels, sidecar)
    ll_over, bt_over = check_label_overlap(labels, sidecar)
    row["geom"] = {"ok": not (diag or wbody or lborder or ll_over or bt_over),
                   "diagonal": len(diag), "wire_body": len(wbody),
                   "label_border": len(lborder), "label_overlap": len(ll_over),
                   "block_text_overlap": len(bt_over),
                   "n_wire_segs": len(wires), "n_labels": len(labels)}
    # 标注归属：每个 des/val 标签中心到所属本体中心的距离（格），取最大
    plan = labels_layer.place_labels(drawing, spec)
    centers = {}
    for dev in drawing.get("devices", []):
        r = dev["body_rect"]
        centers[dev["name"]] = ((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)
    for blk in drawing.get("blocks", []):
        r = blk["rect"]
        centers[blk["name"]] = ((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)
    max_d, worst = 0.0, ""
    for lb in plan:
        if lb["kind"] not in ("des", "val"):
            continue
        c = centers.get(lb["owner"])
        if c is None:
            continue
        bc = ((lb["box"][0] + lb["box"][2]) / 2.0, (lb["box"][1] + lb["box"][3]) / 2.0)
        d = ((bc[0] - c[0]) ** 2 + (bc[1] - c[1]) ** 2) ** 0.5
        if d > max_d:
            max_d, worst = d, "%s/%s" % (lb["owner"], lb["kind"])
    row["labels"] = {"max_dist_cells": round(max_d, 2), "worst": worst,
                     "within_1p5": max_d <= 1.5}
    return row


def make_sheets():
    from PIL import Image, ImageDraw
    groups = [IDS[0:9], IDS[9:18], IDS[18:27], IDS[27:34]]
    cell_w, cell_h, cap_h = 660, 560, 34
    for si, group in enumerate(groups, 1):
        cols = 3
        rows_n = (len(group) + cols - 1) // cols
        sheet = Image.new("RGB", (cols * cell_w, rows_n * (cell_h + cap_h)), "white")
        draw = ImageDraw.Draw(sheet)
        for i, cid in enumerate(group):
            png = os.path.join(SCAN_BASE, "gscan_%s" % cid, "gscan_%s.png" % cid)
            img = Image.open(png)
            img.thumbnail((cell_w - 10, cell_h - 10))
            gx = (i % cols) * cell_w
            gy = (i // cols) * (cell_h + cap_h)
            sheet.paste(img, (gx + 5, gy + cap_h + 2))
            draw.text((gx + 8, gy + 8), cid + "  (" + os.path.basename(png) + ")", fill="black")
            draw.rectangle([gx, gy, gx + cell_w - 1, gy + cap_h + cell_h - 1],
                           outline="#999999")
        out = os.path.join(SHEET_DIR, "sheet-%d.png" % si)
        sheet.save(out)
        print("sheet-%d.png: %s" % (si, " ".join(group)))


def main():
    os.makedirs(os.path.join(ROOT, "test", "out", "b21"), exist_ok=True)
    rows = []
    bad = 0
    for cid in IDS:
        try:
            row = measure_one(cid)
        except Exception as exc:
            row = {"id": cid, "error": "%s: %s" % (type(exc).__name__, exc)}
            bad += 1
        rows.append(row)
        ok = (row.get("oracle", {}).get("ok") and row.get("geom", {}).get("ok")
              and row.get("labels", {}).get("within_1p5") and row.get("same_source"))
        bad += 0 if ok else 1
        print("%-4s oracle=%s geom=%s label_max=%s same_src=%s"
              % (cid, row.get("oracle", {}).get("ok"), row.get("geom", {}).get("ok"),
                 row.get("labels", {}).get("max_dist_cells"),
                 row.get("same_source")))
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=os.path.dirname(OUT_JSON))
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(rows, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT_JSON)
    make_sheets()
    print("扫描完成：%d 张，异常/红 %d；JSON=%s" % (len(rows), bad, OUT_JSON))
    return 0


if __name__ == "__main__":
    import tempfile
    sys.exit(main())
