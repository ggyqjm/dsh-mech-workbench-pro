#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v3 — 出版落盘：TikZ → PDF / PNG / SVG。

``render.tikz.build_tikz()`` 产出 FinalIR（TikZ 源 + page_cells + cell_cm），
本模块调用现有 ``tools/tikz_toolchain.compile_tex``（tectonic + TeX 缓存 +
pymupdf 导出）把 FinalIR 编译成可交付文件。工具链允许被 import；旧
``schematic_grid`` / ``tikz_emit`` / ``schematic_tikz`` 一律不 import。

尺寸政策（与 v1 出版通道同口径）：

* 1 格 = ``cell_cm`` 厘米（来自 LabeledIR 的 label_style / styles）；
* 页面 = 内容 bbox + margin（已在 TikZ 里用 bounding box 锁死）；
* 长边超过 ``page_max_cm``（默认 10cm）→ 整体缩；
* 短边不足 ``page_min_cm``（默认 0 = 不补白边）→ 只补白边，不放大字号/线宽；
* PNG 默认 600dpi，SVG 文字转路径。

确定性：``SOURCE_DATE_EPOCH`` 固定为 0（未显式设置时），同一 FinalIR 在同一
工具链上重复编译得到相同 TikZ 源；PDF/PNG/SVG 的字节哈希写入返回值供
``tools/schc_tikz_probe.py`` 复核。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import sys
from contextlib import contextmanager
from typing import Any, Iterator, Mapping

DEFAULT_CONFIG: dict[str, Any] = {
    "cell_cm": None,        # None = 用 FinalIR 的 cell_cm
    "page_max_cm": 10.0,
    "page_min_cm": 0.0,     # 0 = 严格 bbox+margin；出版下限可设 5.0
    "fit": True,
    "png_dpi": 600,
    "border_pt": 5.6693,    # 2mm（standalone 模板自身的页边）
    "name": "schematic",
    "formats": ("pdf", "png", "svg", "tex"),
}

_TOOLCHAIN = None


def _load_toolchain() -> Any:
    """按 <repo>/tools 定位并缓存 tikz_toolchain（现有产品工具链）。"""
    global _TOOLCHAIN
    if _TOOLCHAIN is not None:
        return _TOOLCHAIN
    here = os.path.dirname(os.path.abspath(__file__))
    repo = os.path.dirname(os.path.dirname(os.path.dirname(here)))
    tools_dir = os.path.join(repo, "tools")
    if tools_dir not in sys.path:
        sys.path.insert(0, tools_dir)
    import tikz_toolchain  # type: ignore  # noqa: E402

    _TOOLCHAIN = tikz_toolchain
    return _TOOLCHAIN


def _cfg(config: Mapping[str, Any] | None) -> dict[str, Any]:
    out = dict(DEFAULT_CONFIG)
    out.update(dict(config or {}))
    return out


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _out_paths(out: str, formats: tuple[str, ...]) -> dict[str, str]:
    """out 可以是 .png/.pdf/.svg 基名或目录；返回每种格式的最终路径。"""
    raw = os.path.abspath(os.path.expanduser(str(out)))
    if raw.endswith((".png", ".pdf", ".svg", ".tex")):
        base = os.path.splitext(raw)[0]
    elif raw.endswith(("/", "\\")):
        base = os.path.join(raw.rstrip("/\\"), "schematic")
    elif os.path.isdir(raw):
        base = os.path.join(raw, "schematic")
    else:
        base = raw
    return {ext: base + "." + ext for ext in formats}


@contextmanager
def _reproducible_env() -> Iterator[None]:
    """SOURCE_DATE_EPOCH 缺省固定 0，让 tectonic 的 PDF 时间戳可复现。"""
    key = "SOURCE_DATE_EPOCH"
    previous = os.environ.get(key)
    if previous is None:
        os.environ[key] = "0"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop(key, None)


def publish(final: Mapping[str, Any], out: str,
            config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """FinalIR → PDF/PNG/SVG/TEX 落盘。

    返回工具链 summary 的超集：
        ok, pdf, png, svg, tex, page_cm, cell_cm, scale,
        png_w, png_h, fetched, engine, pdf_cache, hashes
    """
    if not isinstance(final, Mapping) or not final.get("tex"):
        raise ValueError("publish 需要 build_tikz() 返回的 FinalIR（含 tex）")
    cfg = _cfg(config)
    tex = str(final["tex"])
    if "\\scalebox{1.0000}" not in tex:
        raise ValueError("TikZ 源缺少 \\scalebox{1.0000} 占位符，无法尺寸校准")
    cell_cm = cfg.get("cell_cm") or final.get("cell_cm") or 1.0
    cell_cm = float(cell_cm)
    if cell_cm <= 0:
        raise ValueError("cell_cm must be positive, got %r" % (cell_cm,))
    page = final.get("page_cells") or {}
    page_w = float(page.get("w", 2.0))
    page_h = float(page.get("h", 2.0))
    # pass-1 目标：仅作为工具链的校准基准/缓存键；ink 模式实际尺寸由
    # scalebox = cell_cm 决定，页面随内容走。
    target_cm = round(max(page_w, page_h) * cell_cm + 0.4, 4)

    formats = tuple(str(x).lower() for x in (cfg.get("formats") or ("pdf", "png", "svg", "tex")))
    paths = _out_paths(str(out), formats)
    for path in paths.values():
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)

    toolchain = _load_toolchain()
    png_dpi = int(cfg.get("png_dpi") or 600)
    border_pt = float(cfg.get("border_pt", 2.0))
    info: dict[str, Any] | None = None

    def _compile(ink_scale: float, border: float) -> dict[str, Any]:
        return toolchain.compile_tex(
            tex, str(cfg.get("name") or "schematic"), target_cm,
            ink_scale=ink_scale, border_pt=border, png_dpi=png_dpi)

    with _reproducible_env():
        info = _compile(cell_cm, border_pt)
        if cfg.get("fit", True):
            page_cm = info.get("page_cm") or {}
            long_cm = max(float(page_cm.get("w", 0.0)), float(page_cm.get("h", 0.0)))
            short_cm = min(float(page_cm.get("w", 0.0)), float(page_cm.get("h", 0.0)))
            if long_cm > float(cfg["page_max_cm"]) + 1e-9:
                # 留 0.2cm 余量：页边（border）不随 scalebox 缩放，按 10.00
                # 反算会得到 10.1~10.2 的实测页（v1 同口径）。
                target_cm_fit = max(float(cfg["page_max_cm"]) - 0.20, 1.0)
                factor = target_cm_fit / long_cm
                info = _compile(float(info["scale"]) * factor, border_pt)
                page_cm = info.get("page_cm") or {}
                short_cm = min(float(page_cm.get("w", 0.0)), float(page_cm.get("h", 0.0)))
            if short_cm < float(cfg["page_min_cm"]) - 1e-9:
                pad_cm = (float(cfg["page_min_cm"]) - short_cm) / 2.0
                info = _compile(float(info["scale"]), border_pt + pad_cm * 28.4528)

    assert info is not None
    if not info.get("pdf") or not os.path.isfile(str(info["pdf"])):
        raise RuntimeError("TikZ 出版失败：toolchain 未产出 PDF（info=%r）" % (info,))
    # ---- 把工具链产物复制到最终路径（校验与复制同函数收口）----
    source = {"pdf": info["pdf"], "png": info.get("png"), "svg": info.get("svg"),
              "tex": info.get("tex")}
    result: dict[str, Any] = {
        "ok": True,
        "page_cm": dict(info.get("page_cm") or {}),
        "cell_cm": round(float(info.get("scale", cell_cm)), 6),
        "requested_cell_cm": cell_cm,
        "scale": float(info.get("scale", cell_cm)),
        "png_w": info.get("png_w"),
        "png_h": info.get("png_h"),
        "fetched": bool(info.get("fetched", False)),
        "engine": info.get("engine"),
        "cache_dir": info.get("cache_dir"),
        "pdf_cache": info.get("pdf_cache"),
        "hashes": {},
    }
    for ext in formats:
        src = source.get(ext)
        if not src or not os.path.isfile(str(src)):
            # v3 fail-loud: a requested artifact that the toolchain did not
            # produce is a hard error, never a silent partial success.
            raise RuntimeError(
                "TikZ 出版失败：请求的 %s 产物缺失（toolchain 未生成 %r）"
                % (ext, src))
        dest = paths[ext]
        if os.path.abspath(str(src)) != os.path.abspath(dest):
            shutil.copyfile(str(src), dest)
        result[ext] = dest
        result["hashes"][ext] = _sha256(dest)
    result["tex_template_sha256"] = hashlib.sha256(tex.encode("utf-8")).hexdigest()
    return result


def publish_tex(tex: str, out: str, *, page_cells: Mapping[str, Any],
                cell_cm: float = 0.9, config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """便捷入口：直接给 TikZ 源 + page_cells 编译（不做 LabeledIR 展开）。"""
    final = {"tex": str(tex), "page_cells": dict(page_cells), "cell_cm": float(cell_cm)}
    return publish(final, out, config=config)


__all__ = ["DEFAULT_CONFIG", "publish", "publish_tex"]
