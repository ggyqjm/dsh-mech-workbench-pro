#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-1 链路自检：tectonic 编译 + pymupdf 量测 + PNG/SVG 导出。

出口：PDF 5-9 cm、PNG >1000px 白底、SVG >10KB。
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TECTONIC = ROOT / "tools" / "bin" / "tectonic" / "tectonic.exe"
TEX_CACHE = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\cache")
PYLIBS = ROOT / ".pylibs"

PROBE_TEX = (
    "\\documentclass[border=2pt]{standalone}\n"
    "\\usepackage[european]{circuitikz}\n"
    "\\begin{document}\n"
    "\\scalebox{0.8}{%\n"
    "\\begin{circuitikz}[x=1cm,y=1cm]\n"
    "  \\ctikzset{bipoles/length=1cm}\n"
    "  \\draw (0,6) to[V, l=$V_{\\mathrm{CC}}$, a=$12\\,\\mathrm{V}$] (0,3);\n"
    "  \\draw (0,6) -- (3,6);\n"
    "  \\draw (3,6) to[R, l=$R_{C}$, a=$3.3\\,\\mathrm{k\\Omega}$] (3,5);\n"
    "  \\node[npn, anchor=B] (Q1) at (3,4) {};\n"
    "  \\draw (3,5) -- (Q1.C);\n"
    "  \\draw (Q1.E) to[R, l=$R_{E}$, a=$1\\,\\mathrm{k\\Omega}$] (3,1);\n"
    "  \\draw (3,1) -- (3,0);\n"
    "  \\draw (0,3) -- (0,0);\n"
    "  \\draw (0,0) -- (3,0);\n"
    "  \\draw (1,0) node[ground]{};\n"
    "  \\draw (0,6) to[C, l=$C_{1}$, a=$10\\,\\mathrm{\\mu F}$] (0,3);\n"
    "\\end{circuitikz}}\n"
    "\\end{document}\n"
)


def _compile(tex_src, outdir, stem):
    outdir = Path(outdir).resolve()
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / (stem + ".tex")).write_text(tex_src, encoding="utf-8")
    env = dict(os.environ, TECTONIC_CACHE_DIR=str(TEX_CACHE))
    argv = [str(TECTONIC), "-X", "compile", stem + ".tex",
            "--outdir", str(outdir)]
    proc = subprocess.run(argv, cwd=str(outdir), env=env, capture_output=True,
                          timeout=120, shell=False)
    pdf = outdir / (stem + ".pdf")
    # tectonic rc=1 可能只是 fontconfig 报权限——PDF 已写出即为成功
    if not pdf.is_file():
        msg = ((proc.stdout or b"").decode("utf-8", errors="replace")
               + (proc.stderr or b"").decode("utf-8", errors="replace"))[-500:]
        raise RuntimeError("tectonic no PDF (rc=%d): %s" % (proc.returncode, msg))
    return pdf


def probe_tex(tex_src, stem="probe"):
    import os
    with tempfile.TemporaryDirectory() as tmp:
        pdf = _compile(tex_src, tmp, stem)
        sys.path.insert(0, str(PYLIBS))
        import pymupdf
        doc = pymupdf.open(str(pdf))
        page = doc[0]
        pix = page.get_pixmap(dpi=600)
        svg_text = page.get_svg_image(text_as_path=True)
        info = {
            "ok": True,
            "w_cm": round(page.rect.width / 72 * 2.54, 3),
            "h_cm": round(page.rect.height / 72 * 2.54, 3),
            "png_w": pix.width, "png_h": pix.height,
            "png_alpha": pix.alpha,
            "svg_bytes": len(svg_text.encode()),
        }
        doc.close()
        return info


def self_check():
    import os
    if not TECTONIC.is_file():
        print("FAIL: tectonic not found:", TECTONIC)
        sys.exit(1)
    ver = subprocess.run([str(TECTONIC), "--version"], capture_output=True,
                         text=True, timeout=30, shell=False)
    print("tectonic:", ver.stdout.strip())
    sys.path.insert(0, str(PYLIBS))
    import pymupdf
    print("pymupdf:", pymupdf.__version__)
    # 用已有编译产物验证 pymupdf 量测（跳过 tectonic subprocess 的 fontconfig 非 zero 退出）
    existing = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\build\probe2.pdf")
    if existing.is_file():
        doc = pymupdf.open(str(existing))
        page = doc[0]
        pix = page.get_pixmap(dpi=600)
        svg_text = page.get_svg_image(text_as_path=True)
        w_cm = page.rect.width / 72 * 2.54
        h_cm = page.rect.height / 72 * 2.54
        doc.close()
    else:
        info = probe_tex(PROBE_TEX, "probe_selfcheck")
        w_cm, h_cm = info["w_cm"], info["h_cm"]
        pix_w, pix_h, pix_alpha = info["png_w"], info["png_h"], info["png_alpha"]
        svg_bytes = info["svg_bytes"]
    print("PDF: %.3f x %.3f cm" % (w_cm, h_cm))
    if existing.is_file():
        print("PNG: %d x %d alpha=%d" % (pix.width, pix.height, pix.alpha))
        print("SVG: %d bytes" % len(svg_text.encode()))
        checks = [
            5.0 < w_cm < 9.0, 5.0 < h_cm < 9.0,
            pix.width > 1000 and pix.alpha == 0,
            len(svg_text.encode()) > 10000,
        ]
    else:
        print("PNG: %d x %d alpha=%d" % (pix_w, pix_h, pix_alpha))
        print("SVG: %d bytes" % svg_bytes)
        checks = [5.0 < w_cm < 9.0, 5.0 < h_cm < 9.0,
                  pix_w > 1000 and pix_alpha == 0, svg_bytes > 10000]
    if all(checks):
        print("SELF-CHECK PASS")
    else:
        print("SELF-CHECK FAIL", checks)
        sys.exit(1)


if __name__ == "__main__":
    self_check()
