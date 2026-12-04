#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""PNG/SSIM visual regression for the native golden corpus.

The baseline is the rendered figure, not the IR: every electrical corpus entry
is compiled natively, each page is published to PDF (TikZ → tectonic), then the
PDF page is rasterised to a fixed-width 8-bit grayscale image.  The baseline
stores that image plus its page size; a later run compares current vs baseline
with SSIM (window 8) and a pixel-mismatch ratio.

Why rasterise the PDF instead of comparing published PNGs: publish's PNG is
600 dpi (several MB), and its byte hash depends on the rasteriser version.
A fixed 320-pixel raster is stable across TeX versions while still catching a
moved wire, a clipped page, a missing label or a changed page frame.

Baseline files live under ``test/corpus/golden/native_visual/`` with a
manifest; ``--update`` rewrites them.  Pure-stdlib PNG I/O (zlib) means the
gate needs no Pillow; PyMuPDF (vendored in ``.pylibs``) opens the PDF.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
import zlib
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import corpus, pages

BASELINE_DIR = os.path.join("test", "corpus", "golden", "native_visual")
MANIFEST = os.path.join("test", "corpus", "golden", "native_visual.json")
FORMAT = "schc.native-visual.v1"
RASTER_WIDTH = 320
SSIM_MIN = 0.99
PIXEL_MISMATCH_MAX = 0.005
SSIM_WINDOW = 8


# ---------------------------------------------------------------------------
# tiny PNG codec (8-bit grayscale, filter 0 only -- we write the baselines)
# ---------------------------------------------------------------------------
def _png_chunk(tag: bytes, data: bytes) -> bytes:
    return (struct.pack(">I", len(data)) + tag + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))


def write_gray_png(path: str, width: int, height: int, pixels: bytes) -> str:
    """Write an 8-bit grayscale PNG (filter 0 rows, deterministic bytes)."""
    if len(pixels) != width * height:
        raise ValueError("pixels length %d != %d" % (len(pixels), width * height))
    raw = bytearray()
    for y in range(height):
        raw.append(0)
        raw += pixels[y * width:(y + 1) * width]
    payload = b"\x89PNG\r\n\x1a\n"
    payload += _png_chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
    payload += _png_chunk(b"IDAT", zlib.compress(bytes(raw), 9))
    payload += _png_chunk(b"IEND", b"")
    directory = os.path.dirname(os.path.abspath(path))
    if directory:
        os.makedirs(directory, exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(payload)
    return path


def read_gray_png(path: str) -> tuple[int, int, bytes]:
    """Read the grayscale PNGs this module wrote (filter 0, no interlace)."""
    with open(path, "rb") as handle:
        blob = handle.read()
    if blob[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("%s is not a PNG" % path)
    pos = 8
    width = height = None
    idat = bytearray()
    depth = color = None
    while pos < len(blob):
        length = struct.unpack(">I", blob[pos:pos + 4])[0]
        tag = blob[pos + 4:pos + 8]
        data = blob[pos + 8:pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, depth, color, _comp, _filt, interlace = struct.unpack(
                ">IIBBBBB", data)
            if depth != 8 or color != 0 or interlace != 0:
                raise ValueError("%s: only 8-bit grayscale PNG baselines are supported"
                                 % path)
        elif tag == b"IDAT":
            idat += data
        elif tag == b"IEND":
            break
    raw = zlib.decompress(bytes(idat))
    assert width is not None and height is not None
    stride = width + 1
    pixels = bytearray(width * height)
    for y in range(height):
        row = raw[y * stride:(y + 1) * stride]
        if row[0] != 0:
            raise ValueError("%s: unsupported PNG filter %d" % (path, row[0]))
        pixels[y * width:(y + 1) * width] = row[1:]
    return width, height, bytes(pixels)


# ---------------------------------------------------------------------------
# PDF rasterisation
# ---------------------------------------------------------------------------
def _pymupdf() -> Any:
    try:
        import pymupdf  # type: ignore
        return pymupdf
    except ImportError:
        pass
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    pylibs = os.path.join(repo, ".pylibs")
    if os.path.isdir(pylibs) and pylibs not in sys.path:
        sys.path.insert(0, pylibs)
    import pymupdf  # type: ignore  # noqa: F401
    return pymupdf


def rasterize_pdf(pdf_path: str, width: int = RASTER_WIDTH
                  ) -> tuple[int, int, bytes]:
    """Render page 1 of *pdf_path* to ``(w, h, gray bytes)`` at fixed width."""
    fitz = _pymupdf()
    doc = fitz.open(pdf_path)
    try:
        page = doc[0]
        rect = page.rect
        if rect.width <= 0:
            raise ValueError("PDF page has zero width: %s" % pdf_path)
        zoom = float(width) / float(rect.width)
        pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom),
                              colorspace=fitz.csGRAY, alpha=False)
        return int(pix.width), int(pix.height), bytes(pix.samples)
    finally:
        doc.close()


# ---------------------------------------------------------------------------
# SSIM
# ---------------------------------------------------------------------------
def _integral(values: Sequence[float], w: int, h: int) -> list[float]:
    out = [0.0] * ((w + 1) * (h + 1))
    stride = w + 1
    for y in range(h):
        row_sum = 0.0
        base = y * w
        for x in range(w):
            row_sum += values[base + x]
            out[(y + 1) * stride + (x + 1)] = out[y * stride + (x + 1)] + row_sum
    return out


def _win_sum(integral: list[float], stride: int, x: int, y: int,
             win: int) -> float:
    x1, y1 = x + win, y + win
    return (integral[y1 * stride + x1] - integral[y * stride + x1]
            - integral[y1 * stride + x] + integral[y * stride + x])


def ssim_gray(a: bytes, b: bytes, width: int, height: int,
              win: int = SSIM_WINDOW) -> float:
    """Mean SSIM over non-overlapping ``win`` windows (pure Python)."""
    if len(a) != width * height or len(b) != width * height:
        raise ValueError("image size mismatch")
    try:
        import numpy as np  # type: ignore
    except Exception:  # noqa: BLE001 - pure-Python fallback below
        np = None
    if np is not None:
        aa = np.frombuffer(a, dtype=np.uint8).astype(np.float64).reshape(height, width)
        bb = np.frombuffer(b, dtype=np.uint8).astype(np.float64).reshape(height, width)
        c1 = (0.01 * 255) ** 2
        c2 = (0.03 * 255) ** 2
        total = 0.0
        count = 0
        for y in range(0, height - win + 1, win):
            ay = aa[y:y + win]
            by = bb[y:y + win]
            for x in range(0, width - win + 1, win):
                ax = ay[:, x:x + win].ravel()
                bx = by[:, x:x + win].ravel()
                ma = float(ax.mean())
                mb = float(bx.mean())
                va = float(ax.var())
                vb = float(bx.var())
                cov = float(((ax - ma) * (bx - mb)).mean())
                num = (2 * ma * mb + c1) * (2 * cov + c2)
                den = (ma * ma + mb * mb + c1) * (va + vb + c2)
                total += num / den if den else 1.0
                count += 1
        return total / max(1, count)
    # ---- pure-Python integral-image SSIM ---------------------------------
    n = width * height
    aa = [float(v) for v in a]
    bb = [float(v) for v in b]
    aa2 = [v * v for v in aa]
    bb2 = [v * v for v in bb]
    ab = [aa[i] * bb[i] for i in range(n)]
    ia = _integral(aa, width, height)
    ib = _integral(bb, width, height)
    ia2 = _integral(aa2, width, height)
    ib2 = _integral(bb2, width, height)
    iab = _integral(ab, width, height)
    stride = width + 1
    area = float(win * win)
    c1 = (0.01 * 255) ** 2
    c2 = (0.03 * 255) ** 2
    total = 0.0
    count = 0
    for y in range(0, height - win + 1, win):
        for x in range(0, width - win + 1, win):
            sa = _win_sum(ia, stride, x, y, win)
            sb = _win_sum(ib, stride, x, y, win)
            sa2 = _win_sum(ia2, stride, x, y, win)
            sb2 = _win_sum(ib2, stride, x, y, win)
            sab = _win_sum(iab, stride, x, y, win)
            ma, mb = sa / area, sb / area
            va = sa2 / area - ma * ma
            vb = sb2 / area - mb * mb
            cov = sab / area - ma * mb
            num = (2 * ma * mb + c1) * (2 * cov + c2)
            den = (ma * ma + mb * mb + c1) * (va + vb + c2)
            total += num / den if den else 1.0
            count += 1
    return total / max(1, count)


def pixel_mismatch(a: bytes, b: bytes, threshold: int = 8) -> float:
    """Fraction of pixels whose absolute difference exceeds *threshold*."""
    if len(a) != len(b):
        raise ValueError("image size mismatch")
    bad = sum(1 for x, y in zip(a, b) if abs(x - y) > threshold)
    return bad / float(max(1, len(a)))


# ---------------------------------------------------------------------------
# rendering one corpus entry
# ---------------------------------------------------------------------------
def _safe_name(text: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in str(text))


def render_entry(entry: corpus.CorpusEntry, symbols: Mapping[str, Any],
                 out_dir: str, config: Mapping[str, Any] | None = None,
                 logger: Callable[[str], None] | None = None) -> list[dict[str, Any]]:
    """Compile + render every page of one entry to ``<out>/<id>/<page>.pdf``."""
    from . import native_golden

    compiled = native_golden.compile_native(entry.spec, symbols)
    design = compiled["design"]
    labeled = compiled["labeled"]
    pmap = pages.collect(design, placement=compiled["placement"],
                         routed=compiled["routed"], labeled=labeled)
    from ..render import tikz as render_tikz

    rows: list[dict[str, Any]] = []
    for page in pmap.pages:
        sliced = pages.slice_labeled(labeled, page, pmap)
        out = os.path.join(out_dir, _safe_name(entry.id),
                           _safe_name(page.id) + ".pdf")
        os.makedirs(os.path.dirname(out), exist_ok=True)
        result = render_tikz.write(
            sliced, out, page=page.to_dict(), symbols=symbols,
            config={**(dict(config or {})), "formats": ("pdf",)})
        result_pages = (result.get("pages")
                        if isinstance(result.get("pages"), list) else [result])
        for index, item in enumerate(result_pages):
            page_id = page.id if len(result_pages) == 1 else "%s:p%d" % (
                page.id, index + 1)
            rows.append({"page": page_id, "pdf": item.get("pdf"),
                         "tex": item.get("tex"),
                         "page_cm": item.get("page_cm"),
                         "cell_cm": item.get("cell_cm"),
                         "page_cells": item.get("page_cells"),
                         "scene_hash": item.get("scene_hash")})
            if logger:
                logger("rendered %s/%s → %s" % (entry.id, page_id,
                                                item.get("pdf")))
    return rows


# ---------------------------------------------------------------------------
# baseline compare / update
# ---------------------------------------------------------------------------
def _load_json(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8-sig") as handle:
        return json.load(handle)


def _entry_pages(render_rows: Sequence[Mapping[str, Any]], width: int
                 ) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in render_rows:
        w, h, pixels = rasterize_pdf(str(row["pdf"]), width=width)
        out.append({"page": int(str(row["page"]).rsplit("p", 1)[-1])
                    if str(row["page"]).rsplit("p", 1)[-1].isdigit() else 1,
                    "file": "%s__%s.png" % (_safe_name(str(row["page"])), width),
                    "w": w, "h": h, "pixels": pixels,
                    "page_cm": row.get("page_cm"),
                    "cell_cm": row.get("cell_cm"),
                    "sha256": hashlib.sha256(pixels).hexdigest()})
    return out


def run(root: str | None = None, update: bool = False,
        only: Iterable[str] | None = None,
        symbols: Mapping[str, Any] | None = None,
        config: Mapping[str, Any] | None = None,
        out_dir: str | None = None, width: int = RASTER_WIDTH,
        ssim_min: float = SSIM_MIN,
        pixel_max: float = PIXEL_MISMATCH_MAX,
        logger: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Render the native corpus and compare/refresh the PNG baselines."""
    from . import native_golden

    root = root or native_golden.repo_root()
    say = logger or (lambda _msg: None)
    entries = [e for e in corpus.load_corpus(root) if e.is_schematic]
    wanted = set(str(x) for x in (only or ()))
    if wanted:
        entries = [entry for entry in entries if entry.id in wanted]
    if symbols is None:
        symbols = native_golden._load_symbols(root)
    out_dir = out_dir or os.path.join(root, "test", "out", "schc-native-visual")
    baseline_dir = os.path.join(root, BASELINE_DIR)
    manifest_path = os.path.join(root, MANIFEST)
    baseline_manifest: dict[str, Any] = {}
    if os.path.isfile(manifest_path):
        # Load even for --update: a partial update (``--only``) must merge into
        # the existing manifest instead of dropping every other entry.
        baseline_manifest = _load_json(manifest_path)

    import tempfile

    rows: list[dict[str, Any]] = []
    work = tempfile.mkdtemp(prefix="schc-native-visual-")
    say("rendering %d native figure(s) into %s" % (len(entries), work))
    for entry in entries:
        row: dict[str, Any] = {"id": entry.id, "status": "pass", "problems": []}
        try:
            rendered = render_entry(entry, symbols, work, config=config, logger=say)
            pages_now = _entry_pages(rendered, width)
        except Exception as exc:  # noqa: BLE001 - a gate reports, never crashes
            row.update({"status": "error",
                        "problems": ["%s: %s" % (type(exc).__name__, exc)]})
            rows.append(row)
            say("[FAIL] %s render error: %s" % (entry.id, exc))
            continue
        baseline_entry = (baseline_manifest.get("entries") or {}).get(entry.id)
        if update:
            files = []
            for page_row in pages_now:
                path = os.path.join(baseline_dir, entry.id,
                                    str(page_row["file"]))
                write_gray_png(path, page_row["w"], page_row["h"],
                               page_row["pixels"])
                files.append({"page": page_row["page"],
                              "file": "%s/%s" % (entry.id, page_row["file"]),
                              "w": page_row["w"], "h": page_row["h"],
                              "sha256": page_row["sha256"],
                              "page_cm": page_row["page_cm"],
                              "cell_cm": page_row["cell_cm"]})
            baseline_manifest.setdefault("entries", {})[entry.id] = {
                "kind": entry.kind, "pages": files}
            row["pages"] = len(files)
        else:
            if not baseline_entry:
                row["problems"].append("baseline missing (run --update)")
            else:
                base_pages = baseline_entry.get("pages") or []
                if len(base_pages) != len(pages_now):
                    row["problems"].append(
                        "page count %d != baseline %d"
                        % (len(pages_now), len(base_pages)))
                for got, want in zip(pages_now, base_pages):
                    path = os.path.join(root, BASELINE_DIR, str(want.get("file")))
                    if not os.path.isfile(path):
                        row["problems"].append("baseline file missing: %s"
                                               % want.get("file"))
                        continue
                    bw, bh, base = read_gray_png(path)
                    if (bw, bh) != (got["w"], got["h"]):
                        row["problems"].append(
                            "page %s raster %dx%d != baseline %dx%d"
                            % (got["page"], got["w"], got["h"], bw, bh))
                        continue
                    ssim = ssim_gray(base, got["pixels"], bw, bh)
                    mismatch = pixel_mismatch(base, got["pixels"])
                    row.setdefault("ssim", []).append(round(ssim, 6))
                    row.setdefault("mismatch", []).append(round(mismatch, 6))
                    if ssim < ssim_min:
                        row["problems"].append(
                            "page %s SSIM %.4f < %.4f"
                            % (got["page"], ssim, ssim_min))
                    if mismatch > pixel_max:
                        row["problems"].append(
                            "page %s pixel mismatch %.3f%% > %.3f%%"
                            % (got["page"], 100.0 * mismatch, 100.0 * pixel_max))
            row["pages"] = len(pages_now)
        if row["problems"]:
            row["status"] = "fail"
            say("[FAIL] %s: %s" % (entry.id, "; ".join(row["problems"])))
        else:
            say("[PASS] %s (%d page(s), ssim=%s)"
                % (entry.id, row.get("pages", 0),
                   ",".join("%.4f" % s for s in row.get("ssim") or []) or "n/a"))
        rows.append(row)

    if update:
        os.makedirs(baseline_dir, exist_ok=True)
        payload = {
            "format": FORMAT,
            "version": 1,
            "width": width,
            "ssim_min": ssim_min,
            "pixel_mismatch_max": pixel_max,
            "window": SSIM_WINDOW,
            "generated_by": "python -m schc.verify visual --update",
            "entries": {key: baseline_manifest["entries"][key]
                        for key in sorted(baseline_manifest.get("entries") or {})},
        }
        directory = os.path.dirname(os.path.abspath(manifest_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(manifest_path, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=1)
            handle.write("\n")
        say("baseline updated: %s (%d entries)" % (manifest_path, len(payload["entries"])))
        import shutil
        shutil.rmtree(work, ignore_errors=True)
        failed = [row for row in rows if row.get("problems")]
        return {"ok": not failed, "updated": True,
                "entries": len(payload["entries"]),
                "failed": len(failed),
                "manifest": manifest_path, "rows": rows,
                "width": width, "ssim_min": ssim_min,
                "pixel_mismatch_max": pixel_max}

    failed = [row for row in rows if row["problems"]]
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    return {"ok": not failed, "updated": False, "entries": len(rows),
            "failed": len(failed), "manifest": manifest_path,
            "rows": rows, "width": width, "ssim_min": ssim_min,
            "pixel_mismatch_max": pixel_max}


def summary_text(payload: Mapping[str, Any]) -> str:
    if payload.get("updated"):
        return ("visual baseline: UPDATED %d entries (%s)"
                % (payload.get("entries", 0), payload.get("manifest")))
    lines = ["visual regression: %s (%d figures, %d failed)"
             % ("PASS" if payload.get("ok") else "FAIL",
                payload.get("entries", 0), payload.get("failed", 0))]
    for row in payload.get("rows") or []:
        if row.get("problems"):
            lines.append("  FAIL %-6s %s" % (row["id"], "; ".join(row["problems"])[:400]))
    return "\n".join(lines)


__all__ = ["BASELINE_DIR", "MANIFEST", "FORMAT", "RASTER_WIDTH", "SSIM_MIN",
           "PIXEL_MISMATCH_MAX", "write_gray_png", "read_gray_png",
           "rasterize_pdf", "ssim_gray", "pixel_mismatch", "render_entry",
           "run", "summary_text"]