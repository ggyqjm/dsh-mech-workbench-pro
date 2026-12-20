#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 公共 API / 编译流水线入口。

对外只暴露：

    compile_spec(spec, engine="schc") -> summary dict
    render(spec, engine="schc")       -> summary dict（写文件）
    validate(spec)                    -> DesignIR

`engine="schc"` 走 v3 原生 place/route/label/render 管线；
`engine="schc-compat"` 保留 v1 TikZ 兼容后端。原生管线默认输出 TikZ，
显式传 ``render_backend="svg"`` 时直接输出 SVG，并可在 out 为 .png 时
用 PyMuPDF 栅格化成 PNG（无需 tectonic）。
"""
from __future__ import annotations

import os
from typing import Any

from .frontend import elaborate
from .ir import Design, validate_design


def validate(spec: dict[str, Any]) -> Design:
    design = elaborate(spec)
    errors = validate_design(design)
    if errors:
        raise ValueError("; ".join(errors))
    return design


def _rasterize_svg(svg_path: str, png_path: str, dpi: int = 300) -> tuple[int, int]:
    """SVG → PNG using PyMuPDF's vector renderer (no browser/TeX needed)."""
    try:
        import pymupdf  # type: ignore
    except Exception:
        try:
            import fitz as pymupdf  # type: ignore
        except Exception as exc:  # pragma: no cover - dependency guard
            raise RuntimeError(
                "render_backend=svg 且 out 为 PNG 时需要 pymupdf 栅格化；"
                "请安装 pymupdf 或把 out 改为 .svg") from exc
    doc = pymupdf.open(svg_path)
    try:
        if doc.page_count < 1:
            raise RuntimeError("SVG 栅格化失败：没有可用页面")
        page = doc[0]
        pix = page.get_pixmap(dpi=dpi, alpha=False)
        parent = os.path.dirname(os.path.abspath(png_path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        pix.save(png_path)
        return int(pix.width), int(pix.height)
    finally:
        doc.close()


def _native_pipeline(spec: dict[str, Any], design: Design) -> dict[str, Any]:
    """v2 原生编译：place → route → label → TikZ（SVG fallback）。"""
    from .symbols import LIBRARY_DIR, load_library
    from .place import solve as solve_placement
    from .route.router import solve as solve_route
    from .label.solve import solve as solve_labels

    symbols = load_library(LIBRARY_DIR)
    # Ported (usually digital) sheets need a real port band: the port name is
    # drawn in the page margin, so the first gate's pins no longer sit under
    # the label.  A slightly wider margin gives the text room without asking
    # the label solver to fake clearance.
    render_config: dict[str, Any] = {}
    if any(getattr(sheet, "ports", None) for sheet in design.sheets):
        render_config = {"margin": 0.3, "port_labels_outside": False}
    route_config = dict(render_config)
    # Native Hanan grid already adds every pin/escape coordinate exactly; the
    # old digital-only 0.05 uniform lattice made A* 30-100x slower without
    # improving reachability.
    route_config.setdefault("grid", 0.5)
    route_config.setdefault("wire_clearance", 0.04)
    placement = solve_placement(design, symbols, render_config or None)
    routed = solve_route(design, placement, symbols, route_config or None)
    labeled = solve_labels(design, routed, symbols, render_config or None)
    out = str(spec["out"])
    # Fail loud: no silent TikZ→SVG downgrade.  SVG is only used when the
    # caller explicitly asks for it with render_backend="svg".
    if str(spec.get("render_backend") or "").strip().lower() == "svg":
        from .render import svg as render_svg

        wants_png = out.lower().endswith(".png")
        svg_path = out[:-4] + ".svg" if wants_png else out
        render_svg.write(labeled, svg_path, config=render_config or None)
        png_path = out if wants_png else None
        width = height = None
        if png_path:
            width, height = _rasterize_svg(svg_path, png_path)
            bytes_ = os.path.getsize(png_path)
        else:
            bytes_ = os.path.getsize(svg_path)
        from .verify.report import build as build_report
        report = build_report(design, routed=routed, labeled=labeled,
                              symbols=symbols, config=render_config or None)
        result = {"ok": True, "backend": "schc-svg", "out": png_path or svg_path,
                  "svg": svg_path, "page_cm": labeled.get("page"),
                  "label_stats": labeled.get("label_stats"),
                  "report": report, "width": width, "height": height,
                  "bytes": bytes_}
        if png_path:
            result["png"] = png_path
        return result

    from .render import sidecar as render_sidecar
    from .render import tikz as render_tikz
    from .verify.report import build as build_report

    raw = render_tikz.write(labeled, out, config=render_config or None)
    sidecar_path = out[:-4] + ".geom.json" if out.lower().endswith(".png") else out + ".geom.json"
    page_ir = labeled.get("pages")
    if isinstance(page_ir, list) and page_ir:
        render_sidecar.write_pages(labeled, sidecar_path, pages=page_ir,
                                   config=render_config or None)
    else:
        render_sidecar.write(labeled, sidecar_path,
                             config=render_config or None)
    pages = raw.get("pages") if isinstance(raw.get("pages"), list) else None
    if pages:
        # Aggregate while keeping every per-page artifact reachable.
        first = pages[0]
        result = {
            "ok": all(bool(p.get("ok")) for p in pages),
            "backend": "schc-tikz",
            "page_count": len(pages),
            "pages": pages,
            "requested_out": out,
            "out": first.get("png") or out,
            "png": first.get("png"),
            "pdf": first.get("pdf"),
            "svg": first.get("svg"),
            "tex": first.get("tex"),
            "page_cm": first.get("page_cm"),
            "cell_cm": first.get("cell_cm"),
            "width": first.get("png_w"),
            "height": first.get("png_h"),
            "png_files": [p.get("png") for p in pages],
            "pdf_files": [p.get("pdf") for p in pages],
            "svg_files": [p.get("svg") for p in pages],
        }
    else:
        result = dict(raw)
    # TikZ 的发布结果以 png_w/png_h 记录像素尺寸，且单页也会落成 <stem>.p1.png；
    # 工具层（viz_schematic）按 out/width/height/bytes 回传图片，这里统一补齐，
    # 让 out 指向真实存在的主图文件，避免附件服务打开不存在的裸 .png 路径。
    png_path = result.get("png")
    if png_path and os.path.isfile(str(png_path)):
        result.setdefault("requested_out", out)
        result["out"] = png_path
        result.setdefault("width", result.get("png_w"))
        result.setdefault("height", result.get("png_h"))
        result["bytes"] = os.path.getsize(str(png_path))
    result["backend"] = "schc-tikz"
    result["label_stats"] = labeled.get("label_stats")
    result["geom"] = sidecar_path
    report = build_report(design, routed=routed, labeled=labeled,
                          symbols=symbols, config=render_config or None)
    result["report"] = report
    return result


def render(spec: dict[str, Any], engine: str | None = None) -> dict[str, Any]:
    """Compile a spec to files. `out` must be a .png path (sidecar/SVG derived)."""
    if not isinstance(spec, dict):
        raise ValueError("spec 必须是对象")
    if not spec.get("out"):
        raise ValueError("spec.out 必填")
    design = validate(spec)
    chosen = str(engine or spec.get("engine") or "schc").strip().lower()
    if chosen in ("native", "schc", "v3", "schc-native", "v2-native"):
        result = _native_pipeline(spec, design)
        result["engine"] = "schc"
    elif chosen in ("schc-compat", "schc-v1", "v1", "compat"):
        from .legacy.tikz_backend import render_tikz_compat

        result = render_tikz_compat(spec)
        result["engine"] = "schc-compat"
    else:
        raise ValueError("unknown engine %r (use schc or schc-compat)" % chosen)
    result["design"] = {
        "components": len(design.sheet().components),
        "nets": len(design.sheet().nets),
        "ports": len(design.sheet().ports),
    }
    return result


__all__ = ["validate", "render"]
