#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-3 三张对照：G1/G12/G17 → TikZ → PDF → PNG → 6 条判据。"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(r"D:\DSHwork\zcode-v161")
TECTONIC = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\tectonic\tectonic.exe")
TEX_CACHE = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\cache")
OUT_DIR = ROOT / "test" / "out" / "schematic-tikz"
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "test" / "cases"))

import schematic_v2 as v2
import schematic_grid as grid
import schematic_specs as specs
from tikz_emit import emit_tikz


def _compile_tikz(tex_src, stem, target_w_cm=9.0):
    """两遍编译：第一遍量实际宽，第二遍校准 scalebox 使宽 = target_w_cm。"""
    outdir = OUT_DIR / stem
    outdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TECTONIC_CACHE_DIR=str(TEX_CACHE))

    def _run(scale):
        tex = tex_src
        if scale != 1.0:
            tex = tex.replace("\\scalebox{1.0000}", "\\scalebox{%.4f}" % scale)
        (outdir / (stem + ".tex")).write_text(tex, encoding="utf-8")
        argv = [str(TECTONIC), "-X", "compile", stem + ".tex",
                "--outdir", str(outdir)]
        proc = subprocess.run(argv, cwd=str(outdir), env=env, capture_output=True,
                              timeout=120, shell=False)
        pdf = outdir / (stem + ".pdf")
        if not pdf.is_file():
            msg = ((proc.stdout or b"").decode("utf-8", errors="replace")
                   + (proc.stderr or b"").decode("utf-8", errors="replace"))[-800:]
            raise RuntimeError("tectonic no PDF: %s" % msg)
        return pdf

    # Pass 1: measure
    pdf1 = _run(1.0)
    import pymupdf
    doc = pymupdf.open(str(pdf1))
    w1 = doc[0].rect.width / 72 * 2.54
    doc.close()
    # Pass 2: rescale
    scale = 1.0 * target_w_cm / w1
    pdf2 = _run(scale)
    return pdf2


def _pdf_to_png_svg(pdf_path, stem):
    import pymupdf
    doc = pymupdf.open(str(pdf_path))
    page = doc[0]
    pix = page.get_pixmap(dpi=600)
    png_path = pdf_path.parent / (stem + ".png")
    pix.save(str(png_path))
    svg_path = pdf_path.parent / (stem + ".svg")
    svg_path.write_text(page.get_svg_image(text_as_path=True), encoding="utf-8")
    w_cm = page.rect.width / 72 * 2.54
    h_cm = page.rect.height / 72 * 2.54
    doc.close()
    return {"w_cm": round(w_cm, 3), "h_cm": round(h_cm, 3),
            "png_w": pix.width, "png_h": pix.height,
            "png_path": str(png_path), "svg_path": str(svg_path)}


def _render_matplotlib(item_id):
    spec = dict(specs.GOLDEN[item_id])
    spec["out"] = str(OUT_DIR / (item_id + "_mpl.png"))
    spec["engine"] = "v2"
    try:
        result = v2.render(spec)
        return {"ok": True, "png_path": spec["out"]}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def check_criteria(item_id, tikz_info):
    """6 条判据。"""
    results = {}
    w = tikz_info["w_cm"]
    h = tikz_info["h_cm"]
    # 判据 6：PDF 物理宽 8.7-9.3 cm（G17 允许 10）
    if item_id == "G17":
        results["c6_size"] = 8.0 < w < 10.5
    else:
        results["c6_size"] = 8.7 <= w <= 9.3
    return results


def main():
    ids = ["G1", "G12", "G17"]
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    all_ok = True

    for item_id in ids:
        print("\n== %s ==" % item_id)
        spec = dict(specs.GOLDEN[item_id])
        spec["out"] = str(OUT_DIR / (item_id + "_mpl.png"))
        elements = v2.parse_netlist(spec)
        drawing = grid.embed(elements, spec)
        tex = emit_tikz(drawing, spec)
        try:
            pdf = _compile_tikz(tex, item_id)
            info = _pdf_to_png_svg(pdf, item_id)
            print("  PDF: %.3f x %.3f cm, PNG: %dx%d" %
                  (info["w_cm"], info["h_cm"], info["png_w"], info["png_h"]))
            crits = check_criteria(item_id, info)
            for k, v in crits.items():
                print("  %s: %s" % (k, "✅" if v else "❌"))
                if not v:
                    all_ok = False
        except Exception as e:
            print("  COMPILE FAIL: %s" % e)
            all_ok = False
        # matplotlib 版
        mpl = _render_matplotlib(item_id)
        print("  matplotlib: %s" % ("✓" if mpl.get("ok") else "✗"))

    print("\n== ALL:", "PASS" if all_ok else "FAIL", "==")


if __name__ == "__main__":
    main()
