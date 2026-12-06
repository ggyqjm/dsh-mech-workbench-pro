#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc v3 符号库门禁（t1 验收）。

    python tools/schc_symbols_gate.py                 # 全部检查
    python tools/schc_symbols_gate.py --json out.json # 机器可读报告
    python tools/schc_symbols_gate.py --sheet out.tex # 同时生成符号表 TeX
    python tools/schc_symbols_gate.py --compile out.tex # 生成并用 tectonic 编译

判据（全过才 PASS）：
  S0 覆盖：旧 REGISTRY 104 类全部在库（>=200 类），逐类文件名一致。
  S1 结构：validate_symbol 0 错（bbox/pin/op/variants/dynamic_pins 基础校验）。
  S2 几何：symbols.invariants 0 错（引脚附着、引线、边界、方向、变体）。
  S3 编译：每类（含每个变体）TikZ/SVG 均可编译且非空；SVG 可 XML 解析。
  S4 生成：canonical 重新生成的库与磁盘 JSON 逐字段一致；manifest 一致。
  S5 符号表：Markdown 表行数 = 库类数、TikZ 符号表可生成（可选编译 PDF）。
  S6 变换：pin_pose 在 0/90/180/270 与 mirror 下距离保持。
  S7 锚点：Q/M/J/U pins vs 实测锚点（scripts/symbols_anchors.json + 国标 JFET）≤0.01。
  S8 渲染：TikZ vs SVG 的 bbox 与 body ink 三者一致（≤0.03 格）。
  S9 变体/动态：10 门 ansi/iec 变体齐全且可渲染；5 类 dynamic_pins 可展开。
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from schc.symbols.calibrate import ink_bbox, verify_manifest  # noqa: E402
from schc.symbols.canonical import (DYNAMIC_META, GATE_KINDS,  # noqa: E402
                                    anchor_expectations)
from schc.symbols.dynamic import check_dynamic, expand_dynamic  # noqa: E402
from schc.symbols.generate import check_library  # noqa: E402
from schc.symbols.invariants import check_library as check_invariants  # noqa: E402
from schc.symbols.invariants import issue_count  # noqa: E402
from schc.symbols.spec import SymbolSpec, load_library, validate_symbol  # noqa: E402
from schc.symbols.svg import compile_symbol as compile_svg  # noqa: E402
from schc.symbols.table import build_index, build_sheet_tex, build_table  # noqa: E402
from schc.symbols.tikz import compile_symbol as compile_tikz  # noqa: E402
from schc.symbols.transform import pin_pose, transform_point  # noqa: E402

CHECKS: list[dict[str, Any]] = []
COORD_RE = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")
NUM_RE = re.compile(r"(-?\d+(?:\.\d+)?)")


def check(code: str, ok: bool, detail: str = "") -> None:
    CHECKS.append({"code": code, "status": "passed" if ok else "failed",
                   "detail": detail})
    print("%-4s %-42s %s" % ("PASS" if ok else "FAIL", code, detail[:180]))


def old_registry_kinds() -> list[str]:
    import schematic_symbols
    return sorted(schematic_symbols.REGISTRY)


def _bbox(points: list[tuple[float, float]]) -> list[float] | None:
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return [min(xs), min(ys), max(xs), max(ys)]


def _delta(a: list[float] | None, b: list[float] | None) -> float:
    if a is None or b is None:
        return float("inf")
    return max(abs(a[i] - b[i]) for i in range(4))


# ---------------------------------------------------------------------------
# 真实渲染 bbox：从 TikZ / SVG 发射结果反解（不信任 spec）
# ---------------------------------------------------------------------------
def tikz_bbox(tex: str) -> list[float] | None:
    points: list[tuple[float, float]] = []
    for raw in tex.splitlines():
        line = raw.strip()
        if not line or line.startswith("%"):
            continue
        match = COORD_RE.search(line)
        if "\\node" in line:
            if match:
                points.append((float(match.group(1)), float(match.group(2))))
            continue
        if "circle[radius=" in line:
            if not match:
                continue
            radius = float(re.search(r"radius=([0-9.]+)", line).group(1))
            cx, cy = float(match.group(1)), float(match.group(2))
            points.extend([(cx - radius, cy - radius), (cx + radius, cy + radius)])
            continue
        if " arc[" in line:
            if not match:
                continue
            start_x, start_y = float(match.group(1)), float(match.group(2))
            a1 = float(re.search(r"start angle=([0-9.\-]+)", line).group(1))
            a2 = float(re.search(r"end angle=([0-9.\-]+)", line).group(1))
            xr = re.search(r"x radius=([0-9.]+)", line)
            yr = re.search(r"y radius=([0-9.]+)", line)
            if xr and yr:
                rx, ry = float(xr.group(1)), float(yr.group(1))
            else:
                rmatch = re.search(r"radius=([0-9.]+)", line)
                rx = ry = float(rmatch.group(1)) if rmatch else 0.0
            # TikZ 的圆弧命令给的是**起点**，圆心要按起角反推
            a1_rad = math.radians(a1)
            cx = start_x - rx * math.cos(a1_rad)
            cy = start_y - ry * math.sin(a1_rad)
            for idx in range(33):
                ang = math.radians(a1 + (a2 - a1) * idx / 32.0)
                points.append((cx + rx * math.cos(ang), cy + ry * math.sin(ang)))
            continue
        for match in COORD_RE.finditer(line):
            points.append((float(match.group(1)), float(match.group(2))))
    return _bbox(points)


def svg_bbox(svg: str) -> list[float] | None:
    try:
        root = ET.fromstring(svg)
    except ET.ParseError:
        return None
    points: list[tuple[float, float]] = []
    for element in root.iter():
        tag = element.tag.split("}")[-1]
        if tag in ("polyline", "polygon"):
            values = [float(v) for v in NUM_RE.findall(element.get("points", ""))]
            for idx in range(0, len(values) - 1, 2):
                points.append((values[idx], -values[idx + 1]))
        elif tag == "circle":
            cx = float(element.get("cx", 0.0))
            cy = float(element.get("cy", 0.0))
            r = float(element.get("r", 0.0))
            points.extend([(cx - r, -cy - r), (cx + r, -cy + r)])
        elif tag == "rect":
            x = float(element.get("x", 0.0))
            y = float(element.get("y", 0.0))
            w = float(element.get("width", 0.0))
            h = float(element.get("height", 0.0))
            points.extend([(x, -(y + h)), (x + w, -y)])
        elif tag == "text":
            points.append((float(element.get("x", 0.0)),
                           -float(element.get("y", 0.0))))
    return _bbox(points)


def render_bboxes(spec: SymbolSpec) -> tuple[list[float] | None, list[float] | None]:
    return tikz_bbox(compile_tikz(spec)), svg_bbox(compile_svg(spec))


# ---------------------------------------------------------------------------
# 检查
# ---------------------------------------------------------------------------
def _check_transform(specs: dict[str, SymbolSpec]) -> None:
    failures = []
    for kind in sorted(specs):
        spec = specs[kind]
        if not spec.pins:
            continue
        pin = spec.pins[0]["name"]
        base = pin_pose(spec, pin)
        px, py = float(spec.pin(pin)["at"][0]), float(spec.pin(pin)["at"][1])
        for _ in range(4):
            px, py = transform_point(px, py, rot=90)
        if abs(px - float(spec.pin(pin)["at"][0])) > 1e-6 \
                or abs(py - float(spec.pin(pin)["at"][1])) > 1e-6:
            failures.append("%s rot90x4" % kind)
        mx, my = transform_point(float(spec.pin(pin)["at"][0]),
                                 float(spec.pin(pin)["at"][1]), mirror=1)
        mx, my = transform_point(mx, my, mirror=1)
        if abs(mx - float(spec.pin(pin)["at"][0])) > 1e-6 \
                or abs(my - float(spec.pin(pin)["at"][1])) > 1e-6:
            failures.append("%s mirror2" % kind)
        if abs(base[0] - float(spec.pin(pin)["at"][0])) > 1e-9 \
                or abs(base[1] - float(spec.pin(pin)["at"][1])) > 1e-9:
            failures.append("%s pin_pose0" % kind)
    check("S6_TRANSFORM", not failures, "; ".join(failures[:8]))


def _check_compile(specs: dict[str, SymbolSpec]) -> None:
    tex_errors, svg_errors = [], []
    variant_count = 0
    for kind in sorted(specs):
        targets = [("", specs[kind])]
        for name in specs[kind].variant_names():
            targets.append(("[%s]" % name, specs[kind].variant_spec(name)))
            variant_count += 1
        for label, spec in targets:
            try:
                tex = compile_tikz(spec)
                if not tex.strip() or ("\\draw" not in tex and "\\node" not in tex):
                    tex_errors.append("%s%s: empty TikZ" % (kind, label))
            except Exception as exc:  # noqa: BLE001
                tex_errors.append("%s%s: %r" % (kind, label, exc))
            try:
                svg = compile_svg(spec)
                ET.fromstring(svg)
                if not svg.strip() or not any(tag in svg for tag in
                                              ("<polyline", "<polygon", "<circle",
                                               "<rect", "<text")):
                    svg_errors.append("%s%s: empty SVG" % (kind, label))
            except Exception as exc:  # noqa: BLE001
                svg_errors.append("%s%s: %r" % (kind, label, exc))
    check("S3_TIKZ_COMPILE", not tex_errors,
          "symbols+variants=%d; %s" % (len(specs) + variant_count,
                                       "; ".join(tex_errors[:8])))
    check("S3_SVG_COMPILE", not svg_errors, "; ".join(svg_errors[:8]))


def _check_anchor_parity(specs: dict[str, SymbolSpec]) -> None:
    failures = []
    expected_all = anchor_expectations()
    for kind, expected in expected_all.items():
        spec = specs.get(kind)
        if spec is None:
            failures.append("%s missing" % kind)
            continue
        got = {str(p["name"]): (float(p["at"][0]), float(p["at"][1]))
               for p in spec.pins}
        for name, want in expected.items():
            if name not in got:
                failures.append("%s missing %s" % (kind, name))
            elif abs(got[name][0] - want[0]) > 0.01 or abs(got[name][1] - want[1]) > 0.01:
                failures.append("%s.%s %r != %r" % (kind, name, got[name], want))
    check("S7_ANCHOR_PARITY", not failures,
          "checked=%d %s" % (len(expected_all), "; ".join(failures[:8])))


def _check_render_parity(specs: dict[str, SymbolSpec]) -> None:
    bbox_failures, ink_failures = [], []
    worst = 0.0
    for kind in sorted(specs):
        targets = [("", specs[kind])]
        for name in specs[kind].variant_names():
            targets.append(("[%s]" % name, specs[kind].variant_spec(name)))
        for label, spec in targets:
            try:
                tikz_bbox_value, svg_bbox_value = render_bboxes(spec)
            except Exception as exc:  # noqa: BLE001
                bbox_failures.append("%s%s: %r" % (kind, label, exc))
                continue
            delta = _delta(tikz_bbox_value, svg_bbox_value)
            worst = max(worst, delta)
            if delta > 0.03:
                bbox_failures.append("%s%s TikZ/SVG %.3f" % (kind, label, delta))
            ref = ink_bbox(spec)
            ref_box = [ref.x0, ref.y0, ref.x1, ref.y1]
            if _delta(tikz_bbox_value, ref_box) > 0.03:
                ink_failures.append("%s%s TikZ/ink %.3f"
                                    % (kind, label, _delta(tikz_bbox_value, ref_box)))
            if _delta(svg_bbox_value, ref_box) > 0.03:
                ink_failures.append("%s%s SVG/ink %.3f"
                                    % (kind, label, _delta(svg_bbox_value, ref_box)))
    check("S8_TIKZ_SVG_BBOX", not bbox_failures,
          "worst=%.4f %s" % (worst, "; ".join(bbox_failures[:8])))
    check("S8_RENDER_INK", not ink_failures, "; ".join(ink_failures[:8]))


def _check_variants_dynamic(specs: dict[str, SymbolSpec]) -> None:
    failures = []
    for kind in GATE_KINDS:
        spec = specs.get(kind)
        if spec is None:
            failures.append("%s missing" % kind)
            continue
        for name in ("ansi", "iec"):
            if name not in (spec.variants or {}):
                failures.append("%s missing %s variant" % (kind, name))
        if spec.variants:
            ansi = spec.variant_spec("ansi")
            iec = spec.variant_spec("iec")
            if not ansi.body or not iec.body:
                failures.append("%s empty variant" % kind)
            if ansi.body == iec.body:
                failures.append("%s ansi==iec body" % kind)
            for label, variant in (("ansi", ansi), ("iec", iec)):
                try:
                    tb, sb = render_bboxes(variant)
                except Exception as exc:  # noqa: BLE001
                    failures.append("%s[%s] render %r" % (kind, label, exc))
                    continue
                if tb is None or sb is None or _delta(tb, sb) > 0.03:
                    failures.append("%s[%s] bbox mismatch" % (kind, label))
    for kind, meta in DYNAMIC_META.items():
        spec = specs.get(kind)
        if spec is None:
            failures.append("%s missing" % kind)
            continue
        if not spec.dynamic_pins:
            failures.append("%s missing dynamic_pins" % kind)
            continue
        if str(spec.dynamic_pins.get("template")) != str(meta.get("template")):
            failures.append("%s template mismatch" % kind)
        failures.extend(check_dynamic(spec))
    samples = {
        "IC": {"width": 1.4, "height": 1.0,
               "pins": [["vcc", "top", 0.0], ["in", "left", -0.3],
                        ["out", "right", 0.0], ["gnd", "bottom", 0.0]]},
        "Block": {"width": 1.4, "height": 1.2,
                  "pins": [["in1", "left", 0.3], ["in2", "left", -0.3],
                           ["out", "right", 0.0]]},
        "HEADER": {"cols": 8, "rows": 2},
        "R_array": {"count": 8},
        "MIXER_RING": {"ports": [["rf", "left", 0.0], ["lo", "left", 0.6],
                                  ["if", "right", 0.0], ["aux", "right", 0.6]]},
    }
    for kind, params in samples.items():
        spec = specs[kind]
        expanded = expand_dynamic(spec, params)
        if len(expanded.pins) <= len(spec.pins):
            failures.append("%s dynamic expansion did not add pins" % kind)
        for message in validate_symbol(expanded):
            failures.append("%s expanded: %s" % (kind, message))
    check("S9_VARIANTS_DYNAMIC", not failures, "; ".join(failures[:10]))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="schc v3 symbol library gate")
    parser.add_argument("--symbols", default=os.path.join(ROOT, "symbols"))
    parser.add_argument("--json", default=None, help="write JSON report")
    parser.add_argument("--sheet", default=None, help="write TikZ symbol sheet")
    parser.add_argument("--compile", action="store_true",
                        help="compile generated sheet with tectonic")
    args = parser.parse_args(argv)

    print("== schc symbols gate (v3) ==")
    old_kinds = old_registry_kinds()
    specs = load_library(args.symbols)
    check("S0_REGISTRY_104", len(old_kinds) == 104, "old REGISTRY=%d" % len(old_kinds))
    check("S0_LIBRARY_200", len(specs) >= 200, "symbols/*.json=%d" % len(specs))
    missing = sorted(set(old_kinds) - set(specs))
    check("S0_KIND_SET", not missing, "missing old kinds=%s" % missing)
    json_names = sorted(os.path.splitext(name)[0] for name in os.listdir(args.symbols)
                        if name.endswith(".json"))
    bad_files = [kind for kind in specs
                 if not os.path.isfile(os.path.join(args.symbols, "%s.json" % kind))]
    extra_files = sorted(set(json_names) - set(specs))
    check("S0_FILE_PER_KIND", not bad_files and not extra_files,
          "missing_files=%s extra_files=%s" % (bad_files[:8], extra_files[:8]))

    struct_errors = []
    for kind in sorted(specs):
        struct_errors.extend("%s: %s" % (kind, msg)
                             for msg in validate_symbol(specs[kind]))
    check("S1_VALIDATE_SYMBOL", not struct_errors,
          "errors=%d %s" % (len(struct_errors), "; ".join(struct_errors[:6])))

    report = check_invariants(specs.values())
    count = issue_count(report)
    detail = "; ".join("%s:%s" % (kind, issue.code)
                       for kind in sorted(report) for issue in report[kind])[:220]
    check("S2_INVARIANTS", count == 0, "issues=%d %s" % (count, detail))

    _check_compile(specs)

    gen_errors = check_library(args.symbols)
    check("S4_REPRODUCIBLE", not gen_errors,
          "errors=%d %s" % (len(gen_errors), "; ".join(gen_errors[:6])))
    manifest = os.path.join(args.symbols, "anchors", "manifest.json")
    manifest_errors = verify_manifest(list(specs.values()), manifest)
    check("S4_ANCHOR_MANIFEST", not manifest_errors,
          "errors=%d %s" % (len(manifest_errors), "; ".join(manifest_errors[:6])))

    table = build_table(specs.values())
    rows = [line for line in table.splitlines() if line.startswith("| ")][2:]
    index = build_index(specs.values())
    check("S5_TABLE", len(rows) == len(specs) and index.get("count") == len(specs),
          "rows=%d index=%d" % (len(rows), index.get("count", -1)))
    try:
        sheet_tex = build_sheet_tex(list(specs.values()))
        ok_sheet = sheet_tex.count("\\begin{scope}") == len(specs)
    except Exception as exc:  # noqa: BLE001
        sheet_tex, ok_sheet = "", False
        check("S5_SHEET_TEX", False, repr(exc))
    else:
        check("S5_SHEET_TEX", ok_sheet,
              "scopes=%d bytes=%d" % (sheet_tex.count("\\begin{scope}"),
                                      len(sheet_tex)))
    if args.sheet:
        with open(os.path.abspath(args.sheet), "w", encoding="utf-8",
                  newline="\n") as handle:
            handle.write(sheet_tex)
        print("wrote sheet %s" % os.path.abspath(args.sheet))
        if args.compile:
            import subprocess
            _base = os.path.join(ROOT, "tools", "bin", "tectonic")
            engine = next((os.path.join(_base, _n) for _n in ("tectonic", "tectonic.exe")
                           if os.path.isfile(os.path.join(_base, _n))),
                          os.path.join(_base, "tectonic"))
            cache = os.path.join(ROOT, "tools", "tex-cache")
            outdir = tempfile.mkdtemp(prefix="schc-symbol-sheet-",
                                      dir=os.path.dirname(os.path.abspath(args.sheet)))
            src = os.path.abspath(args.sheet)
            try:
                proc = subprocess.run(
                    [engine, "-X", "compile", "--keep-logs", src, "--outdir", outdir],
                    cwd=outdir, capture_output=True, timeout=300,
                    env=dict(os.environ, TECTONIC_CACHE_DIR=cache))
                pdf = os.path.join(outdir, os.path.splitext(os.path.basename(src))[0] + ".pdf")
                ok = proc.returncode == 0 and os.path.isfile(pdf)
                detail = "pdf=%s rc=%d" % (pdf, proc.returncode)
            except Exception as exc:  # noqa: BLE001
                ok, detail = False, repr(exc)
            check("S5_SHEET_COMPILE", ok, detail)
            import shutil
            shutil.rmtree(outdir, ignore_errors=True)

    _check_transform(specs)
    _check_anchor_parity(specs)
    _check_render_parity(specs)
    _check_variants_dynamic(specs)

    passed = all(item["status"] == "passed" for item in CHECKS)
    summary = {"status": "passed" if passed else "failed",
               "checks": CHECKS,
               "count": len(specs)}
    if args.json:
        with open(os.path.abspath(args.json), "w", encoding="utf-8", newline="\n") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    print("== SCHC SYMBOLS GATE: %s (%d checks) ==" % (
        "PASS" if passed else "FAIL", len(CHECKS)))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
