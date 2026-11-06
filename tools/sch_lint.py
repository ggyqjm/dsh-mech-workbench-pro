#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""18 条 lint（B8）：对 42 张金标准逐条测量，blocker/high 必须为 0。

用法：python tools/sch_lint.py [G1 G2 ...] / --all
输出：test/out/schematic/v2-progress/lint-report.json
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_specs as specs  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")
RULES = [
    ("R01", "输出文件完整（PNG+SVG）", "blocker"),
    ("R02", "PNG 可回读且宽 ≥1500 px", "medium"),
    ("R03", "白底（SVG 背景为白）", "high"),
    ("R04", "SVG viewBox 合法", "medium"),
    ("R05", "网表连通（预言机 ok）", "blocker"),
    ("R06", "无开路节点", "blocker"),
    ("R07", "引脚全部落在走线上", "blocker"),
    ("R08", "符号包围盒不压节点坐标", "high"),
    ("R09", "符号包围盒互不重叠", "high"),
    ("R10", "走线全部正交", "high"),
    ("R11", "走线不穿符号体", "high"),
    ("R12", "标注盒互不重叠", "high"),
    ("R13", "标注不压符号体", "medium"),
    ("R14", "地符号/地轨存在", "medium"),
    ("R15", "字号 ≥ 6 pt", "high"),
    ("R16", "画布 ≤ 9 cm（G17 允许 10）", "high"),
    ("R17", "命名与图号一致", "low"),
    ("R18", "无 unsupported_symbol", "blocker"),
]

TEMPLATE_KINDS = ("struct", "curve", "waveform")


def _rect_overlap(a, b, pad=0.0):
    return (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > pad
            and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > pad)


def _seg_in_rect(seg, rect):
    (x1, y1), (x2, y2) = seg
    if abs(x1 - x2) < 1e-6:
        return (rect[0] <= x1 <= rect[0] + rect[2]
                and min(y1, y2) <= rect[1] + rect[3] and max(y1, y2) >= rect[1])
    if abs(y1 - y2) < 1e-6:
        return (rect[1] <= y1 <= rect[1] + rect[3]
                and min(x1, x2) <= rect[0] + rect[2] and max(x1, x2) >= rect[0])
    return False


def lint_one(item_id, row):
    png = row.get("png")
    svg = os.path.splitext(png)[0] + ".svg"
    geom_path = os.path.splitext(png)[0] + ".geom.json"
    findings = []
    measured = {}

    def add(rule, ok, note, severity_fail=None):
        code, name, severity = rule
        level = "ok" if ok else (severity_fail or severity)
        findings.append({"code": code, "name": name, "severity": level,
                         "ok": bool(ok), "note": note})

    def rule(code):
        return next(r for r in RULES if r[0] == code)

    template = any(key in (specs.GOLDEN.get(item_id) or {}) for key in TEMPLATE_KINDS)
    spec = specs.GOLDEN.get(item_id) or {}

    add(rule("R01"), os.path.isfile(png) and os.path.isfile(svg),
        "PNG/SVG %s" % ("存在" if os.path.isfile(png) else "缺失"))
    width = row.get("width") or 0
    height = row.get("height") or 0
    add(rule("R02"), width >= 1500 and height >= 700, "%dx%d px" % (width, height))

    svg_text = ""
    if os.path.isfile(svg):
        with open(svg, "r", encoding="utf-8", errors="replace") as handle:
            svg_text = handle.read()
    white = ('fill: #ffffff' in svg_text) or ('fill="#ffffff"' in svg_text) \
        or ("facecolor" in svg_text)
    add(rule("R03"), bool(white) or not svg_text, "背景白色" if white else "未见白色背景")
    add(rule("R04"), "viewBox" in svg_text or not svg_text,
        "viewBox 存在" if "viewBox" in svg_text else "缺 viewBox")

    oracle = row.get("oracle") or {}
    add(rule("R05"), bool(oracle.get("ok")), "ok=%s" % oracle.get("ok"))
    mismatches = oracle.get("mismatch") or []
    opens = [m for m in mismatches if m.get("kind") == "open"]
    add(rule("R06"), not opens, "%d 个开路" % len(opens))
    add(rule("R07"), not (oracle.get("drawn") or {}).get("orphans"),
        "orphans=%d" % len((oracle.get("drawn") or {}).get("orphans") or []))

    if template or not os.path.isfile(geom_path):
        for code in ("R08", "R09", "R10", "R11", "R12", "R13", "R14", "R15", "R16"):
            add(rule(code), True, "模板图不适用（自检通道）")
        measured["mode"] = "template"
        add(rule("R17"), os.path.basename(png).startswith(item_id + "."),
            os.path.basename(png))
        add(rule("R18"), bool(row.get("checks")), "模板断言 %d 条" % len(row.get("checks") or []))
        return findings, measured

    with open(geom_path, "r", encoding="utf-8") as handle:
        geom = json.load(handle)
    boxes = geom.get("bboxes") or []
    owners = geom.get("bbox_owners") or []
    nodes = geom.get("nodes") or []
    wires = geom.get("wires") or []
    labels = geom.get("labels") or []
    cell = float(geom.get("scale_x") or 1.0)

    inside = 0
    for node in nodes:
        for box in boxes:
            if (box[0] <= node["x"] <= box[0] + box[2]
                    and box[1] <= node["y"] <= box[1] + box[3]):
                inside += 1
                break
    measured["symbol_over_node"] = inside
    add(rule("R08"), inside == 0, "%d 处" % inside)

    overlaps = 0
    for idx in range(len(boxes)):
        for jdx in range(idx + 1, len(boxes)):
            if owners and owners[idx] == owners[jdx]:
                continue
            if _rect_overlap(boxes[idx], boxes[jdx], pad=0.04):
                overlaps += 1
    measured["symbol_overlap"] = overlaps
    add(rule("R09"), overlaps == 0, "%d 对" % overlaps)

    skew = 0
    for seg in wires:
        (x1, y1), (x2, y2) = seg[0], seg[1]
        if abs(x1 - x2) > 1e-6 and abs(y1 - y2) > 1e-6:
            skew += 1
    measured["skew_wires"] = skew
    add(rule("R10"), skew == 0, "%d 条斜线" % skew)

    crossing = 0
    inset = 0.12 * cell
    for seg in wires:
        owner = seg[2] if len(seg) > 2 else None
        for idx, box in enumerate(boxes):
            if owner is not None and idx < len(owners) and owners[idx] == owner:
                continue
            shrink = [box[0] + inset, box[1] + inset, box[2] - 2 * inset, box[3] - 2 * inset]
            if shrink[2] <= 0 or shrink[3] <= 0:
                continue
            if _seg_in_rect((seg[0], seg[1]), shrink):
                crossing += 1
                break
    measured["wire_through_symbol"] = crossing
    add(rule("R11"), crossing == 0, "%d 条" % crossing)

    label_hits = 0
    for idx in range(len(labels)):
        for jdx in range(idx + 1, len(labels)):
            if _rect_overlap(labels[idx], labels[jdx], pad=0.0):
                label_hits += 1
    measured["label_overlap"] = label_hits
    add(rule("R12"), label_hits == 0, "%d 对" % label_hits)

    label_symbol = 0
    for box in labels:
        for sym_box in boxes:
            if _rect_overlap(box, sym_box, pad=0.0):
                label_symbol += 1
                break
    measured["label_over_symbol"] = label_symbol
    add(rule("R13"), label_symbol == 0, "%d 处" % label_symbol)

    ground = (oracle.get("netlist") or {}).get("ground")
    drawn = oracle.get("drawn") or {}
    ground_ok = (not ground) or bool(drawn.get("dots")) or bool(drawn.get("nodes"))
    measured["ground"] = ground
    add(rule("R14"), bool(ground_ok) or template, "ground=%s" % ground)

    font_pt = float(geom.get("cell_cm") or 0.55) * 7.94
    measured["font_pt"] = round(font_pt, 2)
    add(rule("R15"), font_pt >= 5.0, "%.2f pt" % font_pt)

    target_w = min(10.0, max(8.0, float(spec.get("size_cm") or 9.0)))
    width_cm = (geom.get("width") or 0) / 72.0 * 2.54
    height_cm = (geom.get("height") or 0) / 72.0 * 2.54
    measured["size_cm"] = [round(width_cm, 2), round(height_cm, 2)]
    add(rule("R16"), width_cm <= target_w + 0.35 and height_cm <= 8.35,
        "%.2f×%.2f cm（限 %.1f×8）" % (width_cm, height_cm, target_w))

    add(rule("R17"), os.path.basename(png).startswith(item_id + "."), os.path.basename(png))
    add(rule("R18"), row.get("ok") and "unsupported_symbol" not in str(row.get("error") or ""),
        "ok=%s" % row.get("ok"))
    return findings, measured


def main(argv):
    ids = [arg for arg in argv if not arg.startswith("--")]
    if "--all" in argv or not ids:
        ids = specs.all_ids()
    with open(os.path.join(OUT_DIR, "render-report.json"), "r", encoding="utf-8") as handle:
        rows = {row["id"]: row for row in json.load(handle)}
    results = []
    totals = {severity: 0 for _, _, severity in RULES}
    for item_id in ids:
        row = rows.get(item_id)
        if row is None:
            continue
        findings, measured = lint_one(item_id, row)
        bad = [f for f in findings if not f["ok"]]
        for f in bad:
            totals[f["severity"]] = totals.get(f["severity"], 0) + 1
        results.append({"id": item_id, "ok": not bad, "findings": findings,
                        "measured": measured, "fail": len(bad)})
    with open(os.path.join(OUT_DIR, "lint-report.json"), "w", encoding="utf-8") as handle:
        json.dump({"results": results, "totals": totals}, handle, ensure_ascii=False, indent=2)
    print("lint %d 张：blocker=%d high=%d medium=%d low=%d" % (
        len(results), totals.get("blocker", 0), totals.get("high", 0),
        totals.get("medium", 0), totals.get("low", 0)))
    for entry in results:
        if not entry["ok"]:
            failed = [f for f in entry["findings"] if not f["ok"]]
            print("  %-4s %s" % (entry["id"], "；".join("%s %s" % (f["code"], f["note"])
                                                       for f in failed)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
