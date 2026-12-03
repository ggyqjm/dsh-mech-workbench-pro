#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Render-stage probe for schematic compiler v2 (task t4).

Exercises the three deliverables end-to-end without requiring place/route:

  1. label.solve() on hand-routed IR (simple divider + dense resistor grid +
     a wire-caged symbol that forces leader lines),
  2. render.svg.render() and render.sidecar.build(),
  3. parity checks: SVG root hash == sidecar scene hash, identical element
     count, every label text coordinate present in the SVG.

Acceptance gates checked here:

  * label_overlap == 0 for every scenario
  * label_on_wire == 0 for every scenario
  * labels inside page
  * SVG / sidecar same scene hash and same element count
  * at least one leader-line label in the crowded scenario

Usage:
  python tools/schc_render_probe.py [--out DIR] [--json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts.schc.label import solve as label_solve  # noqa: E402
from scripts.schc.label import validate as label_validate  # noqa: E402
from scripts.schc.render import sidecar as sidecar_mod  # noqa: E402
from scripts.schc.render import svg as svg_mod  # noqa: E402

SVG_NS = "{http://www.w3.org/2000/svg}"


# ---------------------------------------------------------------------------
# Minimal fixture symbol library (probe only; the product library lives in
# symbols/*.json and is produced by task t1).
# ---------------------------------------------------------------------------
def _spec(kind: str, pins: list[dict], body: list[dict],
          bbox: list[float], texts: list[dict] | None = None) -> dict:
    return {"kind": kind, "class": "passive", "pins": pins, "body": body,
            "native": {}, "bbox": bbox, "texts": texts or [], "variants": {},
            "capability": "both"}


def fixture_symbols() -> dict[str, dict]:
    resistor = _spec(
        "R",
        [{"name": "1", "number": "1", "etype": "passive", "at": [0.0, 0.9], "dir": "up"},
         {"name": "2", "number": "2", "etype": "passive", "at": [0.0, -0.9], "dir": "down"}],
        [{"op": "polyline", "pts": [[0.0, 0.9], [0.0, 0.45]]},
         {"op": "polyline", "pts": [[0.0, 0.45], [0.18, 0.35], [-0.18, 0.15],
                                    [0.18, -0.15], [-0.18, -0.35], [0.0, -0.45]]},
         {"op": "polyline", "pts": [[0.0, -0.45], [0.0, -0.9]]}],
        [-0.35, -0.9, 0.35, 0.9])
    capacitor = _spec(
        "C",
        [{"name": "1", "number": "1", "etype": "passive", "at": [0.0, 0.7], "dir": "up"},
         {"name": "2", "number": "2", "etype": "passive", "at": [0.0, -0.7], "dir": "down"}],
        [{"op": "polyline", "pts": [[0.0, 0.7], [0.0, 0.12]]},
         {"op": "polyline", "pts": [[-0.35, 0.12], [0.35, 0.12]]},
         {"op": "polyline", "pts": [[-0.35, -0.12], [0.35, -0.12]]},
         {"op": "polyline", "pts": [[0.0, -0.12], [0.0, -0.7]]}],
        [-0.4, -0.7, 0.4, 0.7])
    source = _spec(
        "V",
        [{"name": "1", "number": "1", "etype": "passive", "at": [0.0, 0.8], "dir": "up"},
         {"name": "2", "number": "2", "etype": "passive", "at": [0.0, -0.8], "dir": "down"}],
        [{"op": "polyline", "pts": [[0.0, 0.8], [0.0, 0.25]]},
         {"op": "circle", "c": [0.0, 0.0], "r": 0.25},
         {"op": "polyline", "pts": [[0.0, -0.25], [0.0, -0.8]]},
         {"op": "polyline", "pts": [[-0.08, 0.08], [0.08, 0.08]]},
         {"op": "polyline", "pts": [[0.0, 0.0], [0.0, 0.16]]},
         {"op": "polyline", "pts": [[-0.08, -0.10], [0.08, -0.10]]}],
        [-0.3, -0.8, 0.3, 0.8])
    ground = _spec(
        "GND",
        [{"name": "1", "number": "1", "etype": "power", "at": [0.0, 0.0], "dir": "up"}],
        [{"op": "polyline", "pts": [[0.0, 0.0], [0.0, -0.12]]},
         {"op": "polyline", "pts": [[-0.22, -0.12], [0.22, -0.12]]},
         {"op": "polyline", "pts": [[-0.14, -0.22], [0.14, -0.22]]},
         {"op": "polyline", "pts": [[-0.06, -0.32], [0.06, -0.32]]}],
        [-0.25, -0.36, 0.25, 0.04])
    return {"R": resistor, "C": capacitor, "V": source, "GND": ground}


# ---------------------------------------------------------------------------
# Scenario builders
# ---------------------------------------------------------------------------
def _design(components: list[dict], nets: list[dict], ports: list[dict],
            sheet: str = "main") -> dict:
    return {"version": 2, "sheets": [{"id": sheet, "components": components,
                                      "nets": nets, "ports": ports,
                                      "constraints": []}],
            "styles": {"theme": "exam", "page": "A4", "grid": 0.5,
                       "font_family": "serif", "cell_cm": 1.0}}


def scenario_simple() -> tuple[dict, dict]:
    comps = [
        {"ref": "V1", "kind": "V", "pose": {"x": 2.0, "y": 4.0, "rot": 0, "mirror": 0},
         "params": {"value": "12V"}},
        {"ref": "R1", "kind": "R", "pose": {"x": 6.0, "y": 7.0, "rot": 0, "mirror": 0},
         "params": {"value": "10k"}},
        {"ref": "R2", "kind": "R", "pose": {"x": 6.0, "y": 4.0, "rot": 0, "mirror": 0},
         "params": {"value": "4k7"}},
        {"ref": "C1", "kind": "C", "pose": {"x": 9.5, "y": 5.5, "rot": 0, "mirror": 0},
         "params": {"value": "100nF"}},
        {"ref": "GND1", "kind": "GND", "pose": {"x": 6.0, "y": 1.0, "rot": 0, "mirror": 0},
         "params": {}},
    ]
    nets = [
        {"name": "VIN", "class": "analog", "pins": ["V1.1", "R1.1"], "constraints": {}},
        {"name": "MID", "class": "analog", "pins": ["R1.2", "R2.1", "C1.1"], "constraints": {}},
        {"name": "GND", "class": "ground", "pins": ["V1.2", "R2.2", "C1.2", "GND1.1"],
         "constraints": {}},
    ]
    ports = [{"name": "IN", "direction": "in", "net": "VIN"},
             {"name": "OUT", "direction": "out", "net": "MID"}]
    wires = [
        {"net": "VIN", "points": [[2.0, 4.8], [2.0, 8.0], [6.0, 8.0], [6.0, 7.9]]},
        {"net": "MID", "points": [[6.0, 6.1], [6.0, 4.9]]},
        {"net": "MID", "points": [[6.0, 5.5], [9.5, 5.5], [9.5, 6.2]]},
        {"net": "GND", "points": [[2.0, 3.2], [2.0, 1.0], [6.0, 1.0]]},
        {"net": "GND", "points": [[9.5, 4.8], [9.5, 0.4], [6.0, 0.4], [6.0, 1.0]]},
    ]
    routed = {"sheet_id": "main", "poses": {c["ref"]: c["pose"] for c in comps},
              "sheet_sizes": {"main": {"w": 12.0, "h": 9.5}},
              "wires": wires,
              "junctions": [{"x": 6.0, "y": 5.5}, {"x": 6.0, "y": 1.0}],
              "opens": [], "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0}}
    return _design(comps, nets, ports), routed


def scenario_dense() -> tuple[dict, dict]:
    comps = []
    nets = []
    wires = []
    cols, rows = 5, 4
    for col in range(cols):
        for row in range(rows):
            ref = "R%d%d" % (col, row)
            comps.append({"ref": ref, "kind": "R",
                          "pose": {"x": 2.0 + col * 2.4, "y": 2.0 + row * 2.4,
                                   "rot": 0, "mirror": 0},
                          "params": {"value": "%dk" % (10 + col * 10 + row)}})
            if row:
                prev = "R%d%d" % (col, row - 1)
                wires.append({"net": "N%d" % col,
                              "points": [[2.0 + col * 2.4, 2.0 + row * 2.4 - 0.9],
                                         [2.0 + col * 2.4, 2.0 + (row - 1) * 2.4 + 0.9]]})
    for col in range(cols):
        nets.append({"name": "N%d" % col, "class": "analog",
                     "pins": ["R%d%d.1" % (col, row) for row in range(rows)]
                             + ["R%d%d.2" % (col, row) for row in range(rows)],
                     "constraints": {}})
    routed = {"sheet_id": "main",
              "poses": {c["ref"]: c["pose"] for c in comps},
              "sheet_sizes": {"main": {"w": 15.0, "h": 12.5}},
              "wires": wires, "junctions": [], "opens": [],
              "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0}}
    return _design(comps, nets, []), routed


def scenario_crowded() -> tuple[dict, dict]:
    comps = [{"ref": "R9", "kind": "R",
              "pose": {"x": 5.0, "y": 5.0, "rot": 0, "mirror": 0},
              "params": {"value": "220"}}]
    nets = [{"name": "A", "class": "analog", "pins": ["R9.1"], "constraints": {}},
            {"name": "B", "class": "analog", "pins": ["R9.2"], "constraints": {}}]
    # A closed wire cage tight around the symbol: every near face is blocked,
    # so the solver must use a leader line.
    wires = [
        {"net": "A", "points": [[4.4, 3.9], [5.6, 3.9], [5.6, 6.1], [4.4, 6.1], [4.4, 3.9]]},
        {"net": "B", "points": [[4.2, 3.0], [4.2, 7.0]]},
    ]
    routed = {"sheet_id": "main", "poses": {"R9": comps[0]["pose"]},
              "sheet_sizes": {"main": {"w": 10.0, "h": 10.0}},
              "wires": wires, "junctions": [], "opens": [],
              "cost": {"wirelength": 0.0, "crossings": 0, "area": 0.0}}
    return _design(comps, nets, []), routed


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------
def _parse_svg(svg_text: str) -> ET.Element:
    return ET.fromstring(svg_text.encode("utf-8"))


def _check_scene(scene_name: str, design: dict, routed: dict, symbols: dict,
                 out_dir: str) -> dict:
    labeled = label_solve(design, routed, symbols)
    result = label_validate(labeled)
    svg_text = svg_mod.render(labeled)
    sidecar = sidecar_mod.build(labeled)
    root = _parse_svg(svg_text)
    page_h = float(sidecar["page"]["h"])
    problems: list[str] = []
    if result["label_overlap"] != 0:
        problems.append("label_overlap=%d" % result["label_overlap"])
    if result["label_on_wire"] != 0:
        problems.append("label_on_wire=%d" % result["label_on_wire"])
    if result["out_of_page"] != 0:
        problems.append("out_of_page=%d" % result["out_of_page"])
    if sidecar["scene_hash"] != root.get("data-scene-hash"):
        problems.append("scene_hash mismatch: svg=%r sidecar=%r"
                        % (root.get("data-scene-hash"), sidecar["scene_hash"]))
    if int(root.get("data-element-count", -1)) != sidecar["element_count"]:
        problems.append("element_count mismatch")
    svg_texts = {}
    for element in root.iter(SVG_NS + "text"):
        svg_texts[element.get("data-id")] = element
    label_missing = 0
    label_mismatch = 0
    for item in sidecar["labels"] + sidecar["net_labels"]:
        node = svg_texts.get(item["id"])
        if node is None:
            label_missing += 1
            continue
        expected_x = round(float(item["x"]), 3)
        expected_y = round(page_h - float(item["y"]), 3)
        if abs(float(node.get("x", 0)) - expected_x) > 1e-3 \
                or abs(float(node.get("y", 0)) - expected_y) > 1e-3:
            label_mismatch += 1
    if label_missing:
        problems.append("svg missing %d labels" % label_missing)
    if label_mismatch:
        problems.append("svg label coordinate mismatch: %d" % label_mismatch)
    os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.join(out_dir, "%s.svg" % scene_name)
    sidecar_path = os.path.join(out_dir, "%s.sidecar.json" % scene_name)
    svg_mod.write(labeled, svg_path)
    sidecar_mod.write(labeled, sidecar_path)
    return {
        "scene": scene_name,
        "ok": not problems,
        "problems": problems,
        "labels": len(labeled["labels"]),
        "net_labels": len(labeled["net_labels"]),
        "leaders": sum(1 for item in labeled["labels"] if item.get("leader")),
        "font_size_pt": labeled["label_stats"]["font_size_pt"],
        "font_scale": labeled["label_stats"]["font_scale"],
        "solver": labeled["label_stats"]["solver"],
        "readability": result,
        "scene_hash": sidecar["scene_hash"],
        "element_count": sidecar["element_count"],
        "svg": svg_path,
        "sidecar": sidecar_path,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="schematic v2 render probe")
    parser.add_argument("--out", default=os.path.join(ROOT, "test", "out", "schc_render_probe"))
    parser.add_argument("--json", action="store_true", help="print machine-readable report")
    args = parser.parse_args(argv)
    symbols = fixture_symbols()
    reports = []
    for name, builder in (("simple", scenario_simple),
                          ("dense", scenario_dense),
                          ("crowded", scenario_crowded)):
        design, routed = builder()
        reports.append(_check_scene(name, design, routed, symbols, args.out))
    crowded = next(item for item in reports if item["scene"] == "crowded")
    if crowded["leaders"] < 1:
        crowded["ok"] = False
        crowded["problems"].append("crowded scenario did not use a leader line")
    passed = all(item["ok"] for item in reports)
    report = {"ok": passed, "scenes": reports}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in reports:
            print("%-8s %s labels=%d net=%d leaders=%d solver=%s"
                  % (item["scene"], "PASS" if item["ok"] else "FAIL",
                     item["labels"], item["net_labels"], item["leaders"], item["solver"]))
            for problem in item["problems"]:
                print("   - " + problem)
        print("== %s ==" % ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
