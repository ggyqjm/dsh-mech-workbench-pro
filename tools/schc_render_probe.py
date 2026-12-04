#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Render-stage probe for schematic compiler v3 (task t5).

Exercises the v3 deliverables end-to-end without requiring place/route:

  1. label.solve() + real TikZ font-metric probe cache (``fontprobe``),
  2. StyleSpec presets (exam/textbook/datasheet), page frame, title block,
     port glyphs and page numbers,
  3. render.svg / render.sidecar / render.tikz from one shared scene,
  4. TikZ/SVG same-source parity (same scene hash + same element id set),
  5. loud TikZ failure (broken engine must raise, never silently degrade),
  6. PageIR multi-page: per-page label.solve slice (page ids) and per-page
     scene hash, sidecar pages, SVG/TikZ pages.

Acceptance gates checked here:

  * label_overlap == 0, label_on_wire == 0, out_of_page == 0 for every scene
  * font metrics come from the committed TikZ probe cache (not the legacy table)
  * all three StyleSpec themes resolve and dress the page
  * frame/title block/port/page-number annotations present
  * TikZ and SVG serialize the identical scene element set
  * a broken TikZ engine raises an exception and leaves no artifact
  * PageIR pages produce distinct per-page scene hashes everywhere

Usage:
  python tools/schc_render_probe.py [--out DIR] [--json]
"""
from __future__ import annotations

import argparse
import copy
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from scripts.schc.label import solve as label_solve  # noqa: E402
from scripts.schc.label import validate as label_validate  # noqa: E402
from scripts.schc.label import fontprobe as fontprobe_mod  # noqa: E402
from scripts.schc.label import metrics as metrics_mod  # noqa: E402
from scripts.schc.render import scene as scene_mod  # noqa: E402
from scripts.schc.render import sidecar as sidecar_mod  # noqa: E402
from scripts.schc.render import style as style_mod  # noqa: E402
from scripts.schc.render import svg as svg_mod  # noqa: E402
from scripts.schc.render import tikz as tikz_mod  # noqa: E402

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
# v3 checks: font probe / style presets / page dressing / parity / loud fail
# ---------------------------------------------------------------------------
def _row(name: str, ok: bool, detail: str = "") -> dict:
    return {"check": name, "ok": bool(ok), "detail": detail}


def check_font_probe() -> dict:
    """Real TikZ font metrics must be loaded from the probe cache."""
    problems: list[str] = []
    cache = metrics_mod.load_font_metrics()
    families: dict[str, int] = {}
    if not cache:
        problems.append("font probe cache missing")
    else:
        for family, entry in sorted((cache.get("families") or {}).items()):
            glyphs = entry.get("glyphs") or {}
            families[family] = len(glyphs)
            if len(glyphs) < 60:
                problems.append("family %s has only %d glyphs" % (family, len(glyphs)))
        import hashlib

        expected = hashlib.sha256(
            fontprobe_mod.build_probe_tex().encode("utf-8")).hexdigest()
        if cache.get("probe_tex_sha256") != expected:
            problems.append("font probe cache is stale (probe tex sha mismatch)")
    source = metrics_mod.metrics_source(metrics_mod.TextStyle())
    if source != "tikz-cache":
        problems.append("metrics source is %r, expected tikz-cache" % source)
    wid = metrics_mod.text_width_em("W", "serif", "tikz")
    tab = metrics_mod.text_width_em("W", "serif", "table")
    if abs(wid - tab) < 1e-6:
        problems.append("probe width equals legacy table (probe not used?)")
    mono = metrics_mod.text_width_em("AV", "mono", "tikz")
    serif = metrics_mod.text_width_em("AV", "serif", "tikz")
    if abs(mono - serif) < 1e-6:
        problems.append("mono and serif metrics identical")
    return {
        "check": "TikZ 字体度量探针缓存（真实度量）",
        "ok": not problems, "problems": problems,
        "families": families, "source": source,
        "W_em": {"tikz": round(wid, 6), "table": round(tab, 6)},
    }


def check_style_presets() -> dict:
    """StyleSpec presets exam/textbook/datasheet resolve as specified."""
    expected = {
        "exam": ("exam", "serif", 10.5),
        "textbook": ("box", "serif", 10.0),
        "datasheet": ("box", "sans", 8.0),
    }
    problems: list[str] = []
    seen: dict[str, dict] = {}
    for theme, (frame, family, size) in expected.items():
        spec = style_mod.resolve_style({"theme": theme}, {})
        seen[theme] = {"frame": spec.frame, "family": spec.font_family,
                       "size_pt": spec.font_size_pt}
        if (spec.frame, spec.font_family, spec.font_size_pt) != (frame, family, size):
            problems.append("%s -> %r" % (theme, seen[theme]))
    override = style_mod.resolve_style({"theme": "exam"},
                                       {"font_size_pt": 12.0, "wire_width_pt": 1.0})
    if override.font_size_pt != 12.0 or override.wire_width_pt != 1.0:
        problems.append("config override ignored")
    return {"check": "StyleSpec 三主题（exam/textbook/datasheet）",
            "ok": not problems, "problems": problems, "resolved": seen}


def _dressed_labeled(theme: str = "textbook", ports: bool = True) -> dict:
    design, routed = scenario_simple()
    design["styles"]["theme"] = theme
    design["styles"]["title_block"] = {
        "title": "RC Low-pass Filter", "author": "SCHC", "date": "2026-12-04",
        "rev": "A",
    }
    if ports:
        design["sheets"][0]["ports"] = [
            {"name": "IN", "direction": "in", "net": "VIN"},
            {"name": "OUT", "direction": "out", "net": "MID"},
            {"name": "GND", "direction": "passive", "net": "GND"},
        ]
    return label_solve(design, routed, fixture_symbols())


def check_page_dressing(out_dir: str) -> dict:
    """Frame, title block, port glyphs and page number are present per page."""
    problems: list[str] = []
    labeled = _dressed_labeled("textbook")
    scene = scene_mod.build_scene(labeled)
    layers = {str(element.get("layer")) for element in scene["elements"]}
    for layer in ("frame", "titleblock", "annotation", "port"):
        if layer not in layers:
            problems.append("missing scene layer %r" % layer)
    roles = {str(item.get("role")) for item in scene["annotations"]}
    for role in ("page_number", "titleblock_title"):
        if role not in roles:
            problems.append("missing annotation role %r" % role)
    page_number = next((item for item in scene["annotations"]
                        if item.get("role") == "page_number"), None)
    if not page_number or page_number.get("text") != "- 1 -":
        problems.append("bad page number: %r" % (page_number,))
    port_names = {item.get("port") for item in scene["annotations"]
                  if str(item.get("role", "")).startswith("port:")}
    if port_names != {"IN", "OUT", "GND"}:
        problems.append("port annotations: %r" % (port_names,))
    port_elements = [element for element in scene["elements"]
                     if str(element.get("layer")) == "port"]
    if len(port_elements) < 3:
        problems.append("port glyph elements=%d" % len(port_elements))
    if not scene["layout"]["content"][1] < scene["layout"]["content"][3]:
        problems.append("layout content rect invalid")
    os.makedirs(out_dir, exist_ok=True)
    svg_text = svg_mod.render_from_scene(scene)
    svg_path = os.path.join(out_dir, "dressed.svg")
    with open(svg_path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(svg_text)
    return {"check": "页框/标题栏/端口/页码", "ok": not problems,
            "problems": problems, "annotations": scene["annotations"],
            "layers": sorted(layers), "svg": svg_path}


def check_theme_dressing(out_dir: str) -> dict:
    """All three themes dress their pages and survive SVG serialization."""
    problems: list[str] = []
    summary: dict[str, dict] = {}
    for theme in ("exam", "textbook", "datasheet"):
        labeled = _dressed_labeled(theme)
        scene = scene_mod.build_scene(labeled)
        layers = {str(element.get("layer")) for element in scene["elements"]}
        summary[theme] = {
            "frame": scene["page"]["frame"],
            "layers": sorted(layers),
            "annotations": len(scene["annotations"]),
            "elements": scene["element_count"],
        }
        if theme == "exam" and "frame" not in layers:
            problems.append("exam frame missing")
        svg_text = svg_mod.render_from_scene(scene)
        root = _parse_svg(svg_text)
        if root.get("data-scene-hash") != scene["scene_hash"]:
            problems.append("%s SVG scene hash mismatch" % theme)
        if root.get("data-theme") != theme:
            problems.append("%s SVG theme attr %r" % (theme, root.get("data-theme")))
        os.makedirs(out_dir, exist_ok=True)
        path = os.path.join(out_dir, "theme-%s.svg" % theme)
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(svg_text)
    return {"check": "三主题页面装饰 + SVG", "ok": not problems,
            "problems": problems, "themes": summary}


def check_parity() -> dict:
    """TikZ and SVG must serialize one and the same scene element list."""
    problems: list[str] = []
    labeled = _dressed_labeled("exam")
    scene = scene_mod.build_scene(labeled)
    scene2 = scene_mod.build_scene(copy.deepcopy(labeled))
    if scene["scene_hash"] != scene2["scene_hash"]:
        problems.append("scene hash not deterministic")
    svg_text = svg_mod.render_from_scene(scene)
    root = _parse_svg(svg_text)
    if root.get("data-scene-hash") != scene["scene_hash"]:
        problems.append("SVG hash != scene hash")
    if int(root.get("data-element-count", -1)) != scene["element_count"]:
        problems.append("SVG element count mismatch")
    svg_ids = {element.get("data-id") for element in root.iter()
               if element.get("data-id")}
    final = tikz_mod.build_tikz(labeled)
    if final["scene_hash"] != scene["scene_hash"]:
        problems.append("TikZ scene hash != scene hash")
    if final["element_count"] != scene["element_count"]:
        problems.append("TikZ element count mismatch")
    sidecar = sidecar_mod.build(labeled)
    if sidecar.get("schema") != "schc.sidecar.v3":
        problems.append("sidecar schema is %r" % sidecar.get("schema"))
    if sidecar.get("scene_hash") != scene["scene_hash"]:
        problems.append("sidecar scene hash != scene hash")
    if (sidecar.get("pages") or [{}])[0].get("scene_hash") != scene["scene_hash"]:
        problems.append("sidecar pages[0] scene hash != scene hash")
    tex_ids = re.findall(r"% schc-id:(\S+)", final["tex"])
    scene_ids = [str(element.get("id")) for element in scene["elements"]]
    if set(tex_ids) != set(scene_ids) or len(tex_ids) != len(scene_ids):
        problems.append("TikZ element ids != scene ids (tex=%d scene=%d)"
                        % (len(tex_ids), len(scene_ids)))
    if set(svg_ids) != set(scene_ids):
        problems.append("SVG element ids != scene ids (svg=%d scene=%d)"
                        % (len(svg_ids), len(scene_ids)))
    return {"check": "TikZ/SVG 同源 parity（同 scene 同 element 集合）",
            "ok": not problems, "problems": problems,
            "scene_hash": scene["scene_hash"], "elements": scene["element_count"],
            "svg_elements": len(svg_ids), "tikz_elements": len(tex_ids)}


def check_tikz_loud(out_dir: str) -> dict:
    """A broken TikZ toolchain must raise, never silently produce nothing."""
    problems: list[str] = []
    labeled = _dressed_labeled("textbook")
    os.makedirs(out_dir, exist_ok=True)
    target = os.path.join(out_dir, "loud-failure.png")
    for path in (target, os.path.splitext(target)[0] + ".pdf"):
        if os.path.exists(path):
            os.remove(path)
    previous = os.environ.get("MECH_TECTONIC")
    os.environ["MECH_TECTONIC"] = os.path.join(out_dir, "no-such-tectonic.exe")
    raised: Exception | None = None
    try:
        tikz_mod.write(labeled, target)
    except Exception as exc:  # noqa: BLE001 - the probe asserts the failure type
        raised = exc
    finally:
        if previous is None:
            os.environ.pop("MECH_TECTONIC", None)
        else:
            os.environ["MECH_TECTONIC"] = previous
    if raised is None:
        problems.append("TikZ failure was swallowed (no exception)")
    message = str(raised or "").lower()
    if raised is not None and not any(token in message
                                      for token in ("tectonic", "engine", "引擎")):
        problems.append("exception does not mention the engine: %r" % str(raised))
    if os.path.exists(target):
        problems.append("failed render left an artifact")
    return {"check": "TikZ 失败大声报错（无静默降级）", "ok": not problems,
            "problems": problems,
            "exception_type": type(raised).__name__ if raised else "",
            "message": str(raised)[:200] if raised else ""}


def check_multipage(out_dir: str) -> dict:
    """PageIR pages -> per-page scene/hash, sidecar pages, SVG and TikZ."""
    problems: list[str] = []
    base = _dressed_labeled("textbook")
    pages: list[dict] = []
    for index, height in ((0, 9.5), (1, 10.5)):
        pages.append({
            "id": "main:p%d" % (index + 1), "sheet": "main",
            "w": 12.0, "h": height, "margin": 0.3, "frame": "box",
            "title_block": {"title": "Page %d" % (index + 1)},
            "components": base["components"], "wires": base["wires"],
            "junctions": base["junctions"], "labels": base["labels"],
            "net_labels": base["net_labels"], "ports": base["ports"],
        })
    labeled = dict(base)
    labeled["pages"] = pages
    labeled.pop("page_annotations", None)
    scenes = scene_mod.build_pages(labeled)
    if len(scenes) != 2:
        problems.append("scene count %d" % len(scenes))
    if len({scene["scene_hash"] for scene in scenes}) != 2:
        problems.append("page scene hashes are not distinct")
    ids = [scene["page"]["id"] for scene in scenes]
    if ids != ["main:p1", "main:p2"]:
        problems.append("page ids %r" % (ids,))
    sidecar = sidecar_mod.build_pages(labeled)
    if sidecar.get("schema") != "schc.sidecar.v3":
        problems.append("multipage sidecar schema is %r" % sidecar.get("schema"))
    side_hashes = [page["scene_hash"] for page in sidecar["pages"]]
    if side_hashes != [scene["scene_hash"] for scene in scenes]:
        problems.append("sidecar page hashes mismatch")
    svg_docs = svg_mod.render_pages(labeled)
    if len(svg_docs) != 2:
        problems.append("svg page count %d" % len(svg_docs))
    else:
        for document, scene in zip(svg_docs, scenes):
            if _parse_svg(document).get("data-scene-hash") != scene["scene_hash"]:
                problems.append("svg page hash mismatch")
    finals = tikz_mod.build_tikz_pages(labeled)
    final_hashes = [final["scene_hash"] for final in finals]
    if final_hashes != [scene["scene_hash"] for scene in scenes]:
        problems.append("tikz page hashes mismatch")
    os.makedirs(out_dir, exist_ok=True)
    svg_paths = svg_mod.write_pages(labeled, os.path.join(out_dir, "multipage.svg"))
    sidecar_path = sidecar_mod.write_pages(labeled, os.path.join(out_dir, "multipage.sidecar.json"))
    if len(svg_paths) != 2 or not all(os.path.isfile(path) for path in svg_paths):
        problems.append("svg page files missing")
    return {"check": "PageIR 多页（scene/sidecar/SVG/TikZ）", "ok": not problems,
            "problems": problems, "pages": len(scenes), "page_ids": ids,
            "scene_hashes": [scene["scene_hash"] for scene in scenes],
            "svg_files": svg_paths, "sidecar": sidecar_path}


def check_label_page_solve() -> dict:
    """label.solve must solve each PageIR page separately and stamp page ids."""
    problems: list[str] = []
    try:
        from scripts.schc import pages as pages_mod
        from scripts.schc.ir import Component, Design, Net, PinRef, Pose, Sheet

        components = [Component("R%d" % index, "R", Pose(2.0, 2.0 + index * 2.0))
                      for index in range(30)]
        nets = [Net("N%d" % index,
                    [PinRef("R%d" % index, "1"), PinRef("R%d" % index, "2")],
                    "analog") for index in range(30)]
        design = Design(sheets=[Sheet(id="main", components=components,
                                      nets=nets, ports=[])],
                        styles={"theme": "textbook", "cell_cm": 0.9})
        page_irs = pages_mod.paginate(design, fixture_symbols())
        if len(page_irs) < 2:
            problems.append("synthetic 30-chain paginated to %d page(s)" % len(page_irs))
        routed = {"sheet_id": "main",
                  "pages": [page.as_dict() for page in page_irs]}
        labeled = label_solve(design, routed, fixture_symbols())
        labeled_pages = labeled.get("pages") or []
        if len(labeled_pages) != len(page_irs):
            problems.append("labeled pages %d != PageIR pages %d"
                            % (len(labeled_pages), len(page_irs)))
        total = 0
        for page in labeled_pages:
            page_id = str(page.get("id") or "")
            labels = page.get("labels") or []
            total += len(labels)
            if not labels:
                problems.append("page %s has no labels" % page_id)
            for label in labels:
                if str(label.get("page") or "") != page_id:
                    problems.append("label %r missing page id %r"
                                    % (label.get("owner"), page_id))
                    break
        if total != len(components):
            problems.append("per-page designators %d != %d"
                            % (total, len(components)))
        top_labels = labeled.get("labels") or []
        if len(top_labels) != total:
            problems.append("top-level labels %d != per-page sum %d"
                            % (len(top_labels), total))
        if any(not label.get("page") for label in top_labels):
            problems.append("top-level label without page id")
        return {"check": "label.solve PageIR 逐页求解/切片",
                "ok": not problems, "problems": problems,
                "pages": len(labeled_pages), "labels": total}
    except Exception as exc:  # noqa: BLE001 - probe must report machine-readable
        return {"check": "label.solve PageIR 逐页求解/切片", "ok": False,
                "problems": ["%s: %s" % (type(exc).__name__, exc)]}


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
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description="schematic v3 render probe")
    parser.add_argument("--out", default=os.path.join(ROOT, "test", "out", "schc_render_probe"))
    parser.add_argument("--json", action="store_true", help="print machine-readable report")
    parser.add_argument("--refresh-font-metrics", action="store_true",
                        help="re-run the TikZ font probe and rewrite the cache first")
    args = parser.parse_args(argv)
    if args.refresh_font_metrics:
        path = fontprobe_mod.write_cache()
        print("font metrics cache rewritten: %s" % path)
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
    checks = [
        check_font_probe(),
        check_style_presets(),
        check_page_dressing(args.out),
        check_theme_dressing(args.out),
        check_parity(),
        check_tikz_loud(args.out),
        check_label_page_solve(),
        check_multipage(args.out),
    ]
    passed = all(item["ok"] for item in reports) and all(item["ok"] for item in checks)
    report = {"ok": passed, "scenes": reports, "v3_checks": checks}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for item in reports:
            print("%-8s %s labels=%d net=%d leaders=%d solver=%s"
                  % (item["scene"], "PASS" if item["ok"] else "FAIL",
                     item["labels"], item["net_labels"], item["leaders"], item["solver"]))
            for problem in item["problems"]:
                print("   - " + problem)
        for item in checks:
            print("%-38s %s %s" % (item["check"], "PASS" if item["ok"] else "FAIL",
                                   ("; ".join(item.get("problems") or []))[:160]))
        print("== %s ==" % ("PASS" if passed else "FAIL"))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
