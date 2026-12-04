#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Deterministic font metrics shared by the label solver and the renderer.

The sidecar must be able to reconstruct the exact text rectangles the solver
used, so this is the single text-measurement implementation for schematic v3.

Two providers are supported:

``tikz`` (default, "real metrics")
    Glyph advance widths measured by :mod:`schc.label.fontprobe` through a
    real TeX/TikZ compile and cached in ``font_metrics_cache.json``.  The
    cache is generated explicitly by
    ``python -m scripts.schc.label.fontprobe --write-cache``; loading it never
    compiles anything.  Missing cache in this mode is a loud error.

``table``
    The historical hand-written Times-like table.  Retained as an explicit
    deterministic fallback for tests/tools and for characters the probe cannot
    typeset (CJK and exotic symbols always fall back per-character).

Widths are expressed in ``em`` (fraction of the font size); the absolute size
is ``font_size_pt`` converted to cells through ``cell_cm``:

    1 cell = cell_cm centimetres  (contract §1)

``text_rect()`` returns a rectangle whose ``(x, y)`` input is the *centre* of
the text box.  That is the anchor convention used by ``LabeledIR``.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from ..geometry import Rect

# Advance width of a Times-like serif face, in em.  Values are grouped so the
# table stays readable; unknown characters fall back to a conservative 0.62 em.
_WIDTH_EM: dict[str, float] = {}
for _ch in "0123456789":
    _WIDTH_EM[_ch] = 0.50
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _WIDTH_EM[_ch] = 0.68
for _ch in "abcdefghijklmnopqrstuvwxyz":
    _WIDTH_EM[_ch] = 0.48
_WIDTH_EM.update({
    " ": 0.25, ".": 0.25, ",": 0.25, ":": 0.28, ";": 0.28,
    "-": 0.33, "–": 0.50, "—": 1.00, "−": 0.56, "+": 0.56,
    "=": 0.56, "/": 0.28, "\\": 0.28, "|": 0.20, "_": 0.50,
    "(": 0.33, ")": 0.33, "[": 0.33, "]": 0.33, "{": 0.48, "}": 0.48,
    "<": 0.56, ">": 0.56, "%": 0.83, "&": 0.78, "@": 0.92,
    "*": 0.50, "#": 0.50, "$": 0.50, "!": 0.33, "?": 0.44,
    "'": 0.20, '"': 0.41, "`": 0.33, "~": 0.54, "^": 0.47,
    "Ω": 0.72, "ω": 0.68, "μ": 0.52, "π": 0.52, "θ": 0.50,
    "φ": 0.56, "°": 0.40, "±": 0.56, "×": 0.56, "÷": 0.56,
    "≤": 0.56, "≥": 0.56, "≈": 0.56, "∞": 0.83, "√": 0.50,
    "∑": 0.75, "Σ": 0.68, "Δ": 0.61, "δ": 0.50, "α": 0.44,
    "β": 0.50, "γ": 0.44, "λ": 0.50, "η": 0.44, "ρ": 0.50,
})
# CJK and other wide glyphs.
_WIDE_RANGES = (
    (0x2E80, 0x9FFF),   # CJK radicals / unified ideographs
    (0xF900, 0xFAFF),
    (0xFF00, 0xFFEF),   # full-width forms
)

TEXT_PAD_X_EM = 0.06     # horizontal breathing room included in the text box
TEXT_PAD_Y_EM = 0.04     # vertical breathing room

METRIC_PROVIDERS = ("auto", "tikz", "table")

_CACHE_BY_PATH: dict[tuple[str, int], dict[str, Any]] = {}


class FontMetricsError(RuntimeError):
    """Raised when real font metrics are requested but unavailable/broken."""

    def __init__(self, code: str, message: str, detail: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.detail:
            out["detail"] = self.detail
        return out


@dataclass(frozen=True)
class TextStyle:
    """Resolved text style in schematic cells."""

    family: str = "serif"
    size_pt: float = 10.0
    cell_cm: float = 1.0
    metrics: str = "auto"

    @property
    def size_cell(self) -> float:
        """Font size (em box height) in cells."""
        return self.size_pt / 72.0 * 2.54 / self.cell_cm

    @property
    def height(self) -> float:
        """Full text box height in cells (one em plus padding)."""
        return self.size_cell * (1.0 + 2.0 * TEXT_PAD_Y_EM)

    @property
    def font_stack(self) -> str:
        family = (self.family or "serif").strip().lower()
        if family in ("serif", "times", "times new roman", "宋体", "simsun"):
            return "Times New Roman, Times, SimSun, serif"
        if family in ("sans", "sans-serif", "arial", "helvetica", "黑体", "simhei"):
            return "Arial, Helvetica, SimHei, sans-serif"
        if family in ("mono", "monospace", "consolas"):
            return "Consolas, Courier New, monospace"
        return self.family


def family_key(family: str | None) -> str:
    """Normalise a user font family to the probe's ``serif|sans|mono`` key."""
    key = str(family or "serif").strip().lower()
    if key in ("serif", "times", "times new roman", "宋体", "simsun"):
        return "serif"
    if key in ("sans", "sans-serif", "arial", "helvetica", "黑体", "simhei"):
        return "sans"
    if key in ("mono", "monospace", "consolas"):
        return "mono"
    return "serif"


def font_metrics_cache_path() -> str:
    """Default on-disk probe cache path (inside the label package)."""
    from . import fontprobe

    return fontprobe.cache_path()


def load_font_metrics(path: str | None = None) -> dict[str, Any] | None:
    """Load and memoise the probe cache.  ``None`` when the file is absent."""
    from . import fontprobe

    target = path or fontprobe.cache_path()
    try:
        stat = __import__("os").stat(target)
    except OSError:
        return None
    key = (str(target), int(stat.st_mtime_ns))
    cached = _CACHE_BY_PATH.get(key)
    if cached is not None:
        return cached
    try:
        data = fontprobe.load_cache(target)
    except fontprobe.FontProbeError as exc:
        raise FontMetricsError(exc.code, exc.message, exc.detail) from exc
    if data is not None:
        _CACHE_BY_PATH[key] = data
    return data


def _glyph_table(family: str, provider: str,
                 path: str | None = None) -> dict[str, dict[str, float]]:
    """Resolved glyph table for *family*; empty when the table provider is used."""
    if provider == "table":
        return {}
    data = load_font_metrics(path)
    if data is None:
        if provider == "tikz":
            raise FontMetricsError(
                "cache_missing",
                "font_metrics='tikz' 但字体度量缓存不存在（%s）——"
                "先运行 python -m scripts.schc.label.fontprobe --write-cache"
                % (path or font_metrics_cache_path()))
        return {}
    entry = (data.get("families") or {}).get(family_key(family)) or {}
    table = entry.get("glyphs") or {}
    if not table and provider == "tikz":
        raise FontMetricsError(
            "family_missing",
            "字体度量缓存缺 family=%r（%s）" % (family_key(family), path or ""))
    return {str(char): dict(values) for char, values in table.items()}


def _char_em(ch: str, glyphs: dict[str, dict[str, float]]) -> float:
    measured = glyphs.get(ch)
    if measured is not None:
        return float(measured.get("width_em", 0.0))
    width = _WIDTH_EM.get(ch)
    if width is not None:
        return width
    code = ord(ch)
    for lo, hi in _WIDE_RANGES:
        if lo <= code <= hi:
            return 1.0
    if ch.isdigit():
        return 0.50
    if ch.isupper():
        return 0.68
    if ch.islower():
        return 0.48
    return 0.62


def text_width_em(text: str, family: str = "serif", metrics: str = "auto",
                  metrics_path: str | None = None) -> float:
    """Advance width of *text* in em using the requested metrics provider."""
    provider = str(metrics or "auto").strip().lower()
    if provider not in METRIC_PROVIDERS:
        raise FontMetricsError(
            "bad_provider",
            "font metrics provider must be one of %r, got %r"
            % (METRIC_PROVIDERS, metrics))
    glyphs = _glyph_table(family, provider, metrics_path)
    return sum(_char_em(ch, glyphs) for ch in (text or ""))


def text_size(text: str, style: TextStyle) -> tuple[float, float]:
    """Return ``(width, height)`` of the text box in cells."""
    width = (text_width_em(text, style.family, style.metrics) * style.size_cell
             + 2.0 * TEXT_PAD_X_EM * style.size_cell)
    height = style.size_cell * (1.0 + 2.0 * TEXT_PAD_Y_EM)
    return (max(width, style.size_cell * 0.5), height)


def text_rect(x: float, y: float, text: str, style: TextStyle) -> Rect:
    """Rectangle centred on ``(x, y)`` for ``text``."""
    width, height = text_size(text, style)
    return Rect(x - width / 2.0, y - height / 2.0, x + width / 2.0, y + height / 2.0)


def resolve_text_style(config: dict | None = None, styles: dict | None = None) -> TextStyle:
    """Merge a label/render config with ``Design.styles`` into a TextStyle."""
    cfg = dict(config or {})
    if isinstance(styles, dict):
        design_styles = dict(styles)
    elif styles is None:
        design_styles = {}
    else:
        design_styles = {}
        for key in ("font_family", "font_size_pt", "cell_cm", "font_metrics",
                    "theme", "page"):
            value = getattr(styles, key, None)
            if value is not None:
                design_styles[key] = value
    family = cfg.get("font_family") or design_styles.get("font_family") or "serif"
    size_pt = cfg.get("font_size_pt")
    if size_pt is None:
        size_pt = design_styles.get("font_size_pt", 10.0)
    cell_cm = cfg.get("cell_cm")
    if cell_cm is None:
        cell_cm = design_styles.get("cell_cm", 1.0)
    metrics = cfg.get("font_metrics") or design_styles.get("font_metrics") or "auto"
    metrics = str(metrics).strip().lower()
    if metrics not in METRIC_PROVIDERS:
        raise FontMetricsError(
            "bad_provider",
            "font_metrics must be one of %r, got %r" % (METRIC_PROVIDERS, metrics))
    try:
        size_pt = float(size_pt)
    except (TypeError, ValueError):
        size_pt = 10.0
    try:
        cell_cm = float(cell_cm)
    except (TypeError, ValueError):
        cell_cm = 1.0
    if cell_cm <= 0:
        cell_cm = 1.0
    if size_pt <= 0:
        size_pt = 10.0
    return TextStyle(family=str(family), size_pt=size_pt, cell_cm=cell_cm,
                     metrics=metrics)


def scaled_style(style: TextStyle, scale: float) -> TextStyle:
    """Return *style* with the font size multiplied by *scale*."""
    return replace(style, size_pt=style.size_pt * float(scale))


def metrics_source(style: TextStyle) -> str:
    """Human-readable provider actually in use (``tikz-cache`` or ``table``)."""
    if style.metrics == "table":
        return "table"
    try:
        if load_font_metrics() is not None:
            return "tikz-cache"
    except FontMetricsError:
        if style.metrics == "tikz":
            raise
    return "table"


__all__ = ["TEXT_PAD_X_EM", "TEXT_PAD_Y_EM", "TextStyle", "FontMetricsError",
           "METRIC_PROVIDERS", "family_key", "font_metrics_cache_path",
           "load_font_metrics", "metrics_source", "text_width_em", "text_size",
           "text_rect", "resolve_text_style", "scaled_style"]
