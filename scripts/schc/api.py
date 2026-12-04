#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — 公共 API / 编译流水线入口。

对外只暴露：

    compile_spec(spec, engine="schc") -> summary dict
    render(spec, engine="schc")       -> summary dict（写文件）
    validate(spec)                    -> DesignIR

`engine="schc"` 当前走 v1 TikZ 兼容后端（保证 42+7 黄金图质量）；
`engine="schc-native"` 走 v2 原生 place/route/label/render 管线。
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
        render_config = {"margin": 0.75, "port_labels_outside": True}
    from .symbols.canonical import GATE_KINDS
    digital_only = bool(design.sheets) and all(
        all(component.kind in GATE_KINDS for component in sheet.components)
        and len(sheet.components) >= 4
        for sheet in design.sheets if sheet.components)
    route_config = dict(render_config)
    if digital_only:
        # Gate pins are deliberately at ±0.175/±0.525 around the symbol
        # centre; a 0.05-cell route grid resolves those endpoints instead of
        # snapping them to 0.5 and leaving open stubs.
        route_config["grid"] = 0.05
    placement = solve_placement(design, symbols, render_config or None)
    routed = solve_route(design, placement, symbols, route_config or None)
    labeled = solve_labels(design, routed, symbols, render_config or None)
    out = str(spec["out"])
    # Fail loud: no silent TikZ→SVG downgrade.  SVG is only used when the
    # caller explicitly asks for it with render_backend="svg".
    if str(spec.get("render_backend") or "").strip().lower() == "svg":
        from .render import svg as render_svg

        svg_path = out[:-4] + ".svg" if out.lower().endswith(".png") else out
        render_svg.write(labeled, svg_path)
        return {"ok": True, "backend": "schc-svg", "out": out,
                "svg": svg_path, "page_cm": labeled.get("page"),
                "label_stats": labeled.get("label_stats")}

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
            "out": out,
            "png": first.get("png"),
            "pdf": first.get("pdf"),
            "svg": first.get("svg"),
            "tex": first.get("tex"),
            "page_cm": first.get("page_cm"),
            "cell_cm": first.get("cell_cm"),
            "png_files": [p.get("png") for p in pages],
            "pdf_files": [p.get("pdf") for p in pages],
            "svg_files": [p.get("svg") for p in pages],
        }
    else:
        result = dict(raw)
    result["backend"] = "schc-tikz"
    result["label_stats"] = labeled.get("label_stats")
    result["geom"] = sidecar_path
    result["report"] = build_report(design, routed=routed, labeled=labeled,
                                    symbols=symbols)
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
