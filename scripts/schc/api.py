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


def _check_component_kinds(design: Design) -> None:
    """Reject unknown component kinds with a readable Chinese error.

    Without this, an unknown ``type`` flows through elaboration and only
    explodes later in the symbol registry as a bare
    ``KeyError: "symbol kind 'XYZ' not found in registry"``.
    """
    from .frontend import KIND_MAP
    from .symbols import LIBRARY_DIR, load_library

    registry = load_library(LIBRARY_DIR)
    # 面向调用方的 type 写法（KIND_MAP 的键）；符号库里的内部 kind 名也可用，
    # 但不铺出来，避免 200 个符号名淹没错误信息。
    supported = sorted(KIND_MAP)
    unknown: list[tuple[str, str, str]] = []
    for sheet in design.sheets:
        for comp in sheet.components:
            if comp.kind not in registry:
                unknown.append((sheet.id, comp.ref, comp.kind))
    if not unknown:
        return
    sheet_id, ref, kind = unknown[0]
    more = "（等 %d 个元件）" % len(unknown) if len(unknown) > 1 else ""
    raise ValueError(
        "未知元件类型 %r（%s/%s）%s；type 支持：%s"
        % (kind, sheet_id, ref, more, "、".join(supported)))


def validate(spec: dict[str, Any]) -> Design:
    design = elaborate(spec)
    errors = validate_design(design)
    if errors:
        raise ValueError("; ".join(errors))
    _check_component_kinds(design)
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
    # SVG → PyMuPDF 链路自带 CJK 字体，只有离线 TeX 通道必须丢弃非 ASCII 页面文字；
    # 显式走 SVG 时允许 spec.title 等中文页眉真正画到图上。
    if str(spec.get("render_backend") or "").strip().lower() == "svg":
        render_config["allow_cjk_text"] = True
    if any(getattr(sheet, "ports", None) for sheet in design.sheets):
        render_config.update({"margin": 0.3, "port_labels_outside": False})
    route_config = dict(render_config)
    # Native Hanan grid already adds every pin/escape coordinate exactly; the
    # old digital-only 0.05 uniform lattice made A* 30-100x slower without
    # improving reachability.
    route_config.setdefault("grid", 0.5)
    route_config.setdefault("wire_clearance", 0.04)
    placement = solve_placement(design, symbols, render_config or None)
    routed = solve_route(design, placement, symbols, route_config or None)
    # 通用门级 DAG：在四种候选布局（原序 / 重心排序 / 输入镜像 / 两者）
    # 中选布线交叉最少且无开路的一组；默认变体 0 的既有结果保持不变，
    # 只有明确更优时才替换，避免回归。
    if (any(str(b.get("kind") or "") in ("textbook_gate", "gate", "textbook_seq")
            for b in (placement.get("blocks") or []))
            and (len(routed.get("opens") or []) > 0
                 or int((routed.get("cost") or {}).get("crossings") or 0) > 0)):
        def _route_key(pl: dict[str, Any], rt: dict[str, Any]) -> tuple:
            cost = rt.get("cost") or {}
            return (len(rt.get("opens") or []),
                    int(cost.get("crossings") or 0),
                    float(cost.get("wirelength") or 0.0))
        best_key = _route_key(placement, routed)
        candidates = [(v, False, None) for v in (0, 1, 2, 3)]
        candidates += [(v, True, None) for v in (0, 1, 2, 3)]
        # 输入端口上下次序的完整小排列：2 输入 2 种、3 输入 6 种。
        candidates += [(0, False, p) for p in range(1, 7)]
        # Deterministic randomised layer-order / mirror candidates: the
        # canonical gate layout is only one of many valid left-to-right
        # embeddings.  Small DAGs benefit strongly from trying alternatives
        # and scoring the real routed wires (crossings, then wirelength).
        candidates += [(v, rev, None) for v in range(4, 40) for rev in (False, True)]
        seen_layouts = set()
        for variant, reverse_ports, port_perm in candidates:
            if variant == 0 and not reverse_ports and port_perm is None:
                continue
            alt_cfg = dict(render_config)
            alt_cfg["gate_layout_variant"] = variant
            alt_rc = dict(route_config)
            if port_perm is not None:
                alt_rc["port_order_perm"] = port_perm
            elif reverse_ports:
                alt_rc["port_order_alpha"] = True
            try:
                alt_placement = solve_placement(design, symbols, alt_cfg or None)
                sig = (tuple(sorted((str(r), round(float(p.get("x", 0.0)), 3),
                                     round(float(p.get("y", 0.0)), 3),
                                     int(p.get("mirror", 0) or 0))
                                    for r, p in (alt_placement.get("poses") or {}).items())),
                       bool(reverse_ports), port_perm)
                if sig in seen_layouts:
                    continue
                seen_layouts.add(sig)
                alt_routed = solve_route(design, alt_placement, symbols,
                                         alt_rc or None)
            except Exception:
                continue
            key = _route_key(alt_placement, alt_routed)
            if key < best_key:
                placement, routed, best_key = alt_placement, alt_routed, key
            # A zero-crossing, fully-connected route is already textbook
            # clean; stop early so the common path stays fast.
            if key[0] == 0 and key[1] == 0:
                break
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
    # 净表级电气契约：与布局/布线无关，先于图纸质量判定电路是否自洽。
    from .verify import electrical
    from .symbols import LIBRARY_DIR, load_library

    elec = electrical.run(design, symbols=load_library(LIBRARY_DIR))
    result["electrical"] = elec
    if spec.get("strict_electrical") and elec.get("errors"):
        raise ValueError("净表电气契约检查失败：%d 个错误（首个 %s）" % (
            len(elec["errors"]), elec["errors"][0].get("message", "")))
    return result


__all__ = ["validate", "render"]
