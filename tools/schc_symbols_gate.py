#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""schc v2 符号库门禁（t1 验收）。

    python tools/schc_symbols_gate.py                 # 全部检查
    python tools/schc_symbols_gate.py --json out.json # 机器可读报告
    python tools/schc_symbols_gate.py --sheet out.tex # 同时生成符号表 TeX
    python tools/schc_symbols_gate.py --compile out.tex # 生成并用 tectonic 编译

判据（全过才 PASS）：
  S0 覆盖：旧 REGISTRY 104 类 ↔ symbols/*.json 104 个，逐类文件名一致。
  S1 结构：validate_symbol 0 错（bbox/pin/op 基础校验）。
  S2 几何：symbols.invariants 0 错（引脚附着、引线、边界、方向）。
  S3 编译：每类 TikZ/SVG 均可编译且非空；SVG 可 XML 解析。
  S4 生成：从旧 REGISTRY 重新捕获+校准的库与磁盘 JSON 逐字段一致；
           anchors/manifest.json 与当前规格一致（防手改）。
  S5 符号表：Markdown 表 104 行、TikZ 符号表可生成（可选编译 PDF）。
  S6 变换：pin_pose 在 0/90/180/270 与 mirror 下距离保持。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from schc.symbols.calibrate import verify_manifest  # noqa: E402
from schc.symbols.generate import check_library, generate_library  # noqa: E402
from schc.symbols.invariants import check_library as check_invariants  # noqa: E402
from schc.symbols.invariants import issue_count  # noqa: E402
from schc.symbols.spec import SymbolSpec, load_library, validate_symbol  # noqa: E402
from schc.symbols.svg import compile_symbol as compile_svg  # noqa: E402
from schc.symbols.table import build_index, build_sheet_tex, build_table  # noqa: E402
from schc.symbols.tikz import compile_symbol as compile_tikz  # noqa: E402
from schc.symbols.transform import pin_pose, transform_point  # noqa: E402

CHECKS: list[dict[str, Any]] = []


def check(code: str, ok: bool, detail: str = "") -> None:
    CHECKS.append({"code": code, "status": "passed" if ok else "failed",
                   "detail": detail})
    print("%-4s %-42s %s" % ("PASS" if ok else "FAIL", code, detail[:160]))


def old_registry_kinds() -> list[str]:
    import schematic_symbols
    return sorted(schematic_symbols.REGISTRY)


def _check_transform(specs: dict[str, SymbolSpec]) -> None:
    failures = []
    for kind in sorted(specs):
        spec = specs[kind]
        if not spec.pins:
            continue
        pin = spec.pins[0]["name"]
        base = pin_pose(spec, pin)
        # 90° 四次回到原位（围绕原点复合旋转）
        px, py = float(spec.pin(pin)["at"][0]), float(spec.pin(pin)["at"][1])
        for _ in range(4):
            px, py = transform_point(px, py, rot=90)
        if abs(px - float(spec.pin(pin)["at"][0])) > 1e-6 \
                or abs(py - float(spec.pin(pin)["at"][1])) > 1e-6:
            failures.append("%s rot90x4" % kind)
        # mirror 两次 = 恒等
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


def _check_compile(specs: dict[str, SymbolSpec]) -> tuple[dict[str, str], dict[str, str]]:
    tex_errors, svg_errors = [], []
    tex_map: dict[str, str] = {}
    svg_map: dict[str, str] = {}
    for kind in sorted(specs):
        spec = specs[kind]
        try:
            tex = compile_tikz(spec)
            tex_map[kind] = tex
            if not tex.strip() or ("\\draw" not in tex and "\\node" not in tex):
                tex_errors.append("%s: empty TikZ" % kind)
        except Exception as exc:  # noqa: BLE001
            tex_errors.append("%s: %r" % (kind, exc))
        try:
            svg = compile_svg(spec)
            svg_map[kind] = svg
            ET.fromstring(svg)
            if not svg.strip() or not any(tag in svg for tag in
                                          ("<polyline", "<polygon", "<circle",
                                           "<rect", "<text")):
                svg_errors.append("%s: empty SVG" % kind)
        except Exception as exc:  # noqa: BLE001
            svg_errors.append("%s: %r" % (kind, exc))
    check("S3_TIKZ_COMPILE", not tex_errors, "; ".join(tex_errors[:8]))
    check("S3_SVG_COMPILE", not svg_errors, "; ".join(svg_errors[:8]))
    return tex_map, svg_map


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="schc v2 symbol library gate")
    parser.add_argument("--symbols", default=os.path.join(ROOT, "symbols"))
    parser.add_argument("--json", default=None, help="write JSON report")
    parser.add_argument("--sheet", default=None, help="write TikZ symbol sheet")
    parser.add_argument("--compile", action="store_true",
                        help="compile generated sheet with tectonic")
    args = parser.parse_args(argv)

    print("== schc symbols gate ==")
    # S0 覆盖
    old_kinds = old_registry_kinds()
    specs = load_library(args.symbols)
    check("S0_REGISTRY_104", len(old_kinds) == 104, "old REGISTRY=%d" % len(old_kinds))
    check("S0_LIBRARY_104", len(specs) == 104, "symbols/*.json=%d" % len(specs))
    check("S0_KIND_SET", set(old_kinds) == set(specs),
          "missing=%s extra=%s" % (sorted(set(old_kinds) - set(specs)),
                                   sorted(set(specs) - set(old_kinds))))
    bad_files = [kind for kind in old_kinds
                 if not os.path.isfile(os.path.join(args.symbols, "%s.json" % kind))]
    check("S0_FILE_PER_KIND", not bad_files, ", ".join(bad_files[:8]))

    # S1 结构
    struct_errors = []
    for kind in sorted(specs):
        struct_errors.extend("%s: %s" % (kind, msg)
                             for msg in validate_symbol(specs[kind]))
    check("S1_VALIDATE_SYMBOL", not struct_errors,
          "errors=%d %s" % (len(struct_errors), "; ".join(struct_errors[:6])))

    # S2 几何
    report = check_invariants(specs.values())
    count = issue_count(report)
    detail = "; ".join("%s:%s" % (kind, issue.code)
                       for kind in sorted(report) for issue in report[kind])[:200]
    check("S2_INVARIANTS", count == 0, "issues=%d %s" % (count, detail))

    # S3 编译
    _check_compile(specs)

    # S4 生成可复现 + 锚点清单
    gen_errors = check_library(args.symbols)
    check("S4_REPRODUCIBLE", not gen_errors,
          "errors=%d %s" % (len(gen_errors), "; ".join(gen_errors[:6])))
    manifest = os.path.join(args.symbols, "anchors", "manifest.json")
    manifest_errors = verify_manifest(list(specs.values()), manifest)
    check("S4_ANCHOR_MANIFEST", not manifest_errors,
          "errors=%d %s" % (len(manifest_errors), "; ".join(manifest_errors[:6])))

    # S5 符号表
    table = build_table(specs.values())
    rows = [line for line in table.splitlines() if line.startswith("| ")][2:]
    index = build_index(specs.values())
    check("S5_TABLE", len(rows) == 104 and index.get("count") == 104,
          "rows=%d index=%d" % (len(rows), index.get("count", -1)))
    try:
        sheet_tex = build_sheet_tex(list(specs.values()))
        ok_sheet = sheet_tex.count("\\begin{scope}") == 104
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
            engine = os.path.join(ROOT, "tools", "bin", "tectonic", "tectonic.exe")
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
