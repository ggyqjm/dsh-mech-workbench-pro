#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""StyleSpec for schematic v3 rendering (contract §3).

``StyleSpec`` is the render-side projection of ``DesignIR.styles`` /
``PageSpec``: theme presets (``exam | textbook | datasheet``), page size,
grid pitch, font, line weights and title-block policy.  The label solver keeps
the text geometry (see :mod:`schc.label.annotations`); this module only decides
how the page is dressed.

Units: page geometry is in schematic cells (1 cell = ``cell_cm`` cm); line
widths in the spec are physical points and are converted to cells for the
backend-neutral scene.  Both TikZ and SVG then consume the same cell values.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from ..label.metrics import TextStyle, family_key

PT_PER_CM = 72.0 / 2.54

PAGE_SIZES_CM: dict[str, tuple[float, float]] = {
    "A4": (21.0, 29.7),
    "A3": (29.7, 42.0),
    "A5": (14.8, 21.0),
    "letter": (21.59, 27.94),
    "legal": (21.59, 35.56),
}

# Theme presets.  The render config / DesignIR.styles override any field.
STYLE_PRESETS: dict[str, dict[str, Any]] = {
    "exam": {
        "theme": "exam", "page": "A4", "grid": 0.5,
        "font_family": "serif", "font_size_pt": 10.5,
        "wire_width_pt": 0.8, "symbol_width_pt": 0.9,
        "frame_width_pt": 0.8, "junction_radius": 0.05,
        "frame": "exam", "margin": 0.35,
        "title_block": {"title": "", "name": "", "id": "", "score": ""},
    },
    "textbook": {
        "theme": "textbook", "page": "A4", "grid": 0.5,
        "font_family": "serif", "font_size_pt": 10.0,
        "wire_width_pt": 0.7, "symbol_width_pt": 0.8,
        "frame_width_pt": 0.6, "junction_radius": 0.045,
        "frame": "box", "margin": 0.30,
        "title_block": {"title": "", "sheet": "", "author": "", "date": "",
                        "rev": ""},
    },
    "datasheet": {
        "theme": "datasheet", "page": "A4", "grid": 0.25,
        "font_family": "sans", "font_size_pt": 8.0,
        "wire_width_pt": 0.5, "symbol_width_pt": 0.6,
        "frame_width_pt": 0.5, "junction_radius": 0.035,
        "frame": "box", "margin": 0.25,
        "title_block": {"title": "", "sheet": "", "author": "", "date": "",
                        "rev": ""},
    },
}


def _attr(obj: object, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


@dataclass(frozen=True)
class StyleSpec:
    """Resolved render style for one design/page."""

    theme: str = "textbook"
    page: str = "A4"
    grid: float = 0.5
    font_family: str = "serif"
    font_size_pt: float = 10.0
    wire_width_pt: float = 0.7
    symbol_width_pt: float = 0.8
    frame_width_pt: float = 0.6
    junction_radius: float = 0.045
    frame: str = "box"
    margin: float = 0.30
    cell_cm: float = 1.0
    font_metrics: str = "auto"
    title_block: dict[str, Any] = field(default_factory=dict)

    # ---- derived geometry ------------------------------------------------
    @property
    def size_cell(self) -> float:
        return self.font_size_pt / PT_PER_CM / max(self.cell_cm, 1e-9)

    @property
    def font_key(self) -> str:
        return family_key(self.font_family)

    @property
    def font_stack(self) -> str:
        return TextStyle(family=self.font_family, size_pt=self.font_size_pt,
                         cell_cm=self.cell_cm, metrics=self.font_metrics).font_stack

    def pt_to_cell(self, value_pt: float) -> float:
        """Convert a physical point width to cells (1 cell = cell_cm cm)."""
        return float(value_pt) / PT_PER_CM / max(self.cell_cm, 1e-9)

    @property
    def wire_width_cell(self) -> float:
        return self.pt_to_cell(self.wire_width_pt)

    @property
    def symbol_width_cell(self) -> float:
        return self.pt_to_cell(self.symbol_width_pt)

    @property
    def frame_width_cell(self) -> float:
        return self.pt_to_cell(self.frame_width_pt)

    def text_style(self) -> TextStyle:
        return TextStyle(family=self.font_family, size_pt=self.font_size_pt,
                         cell_cm=self.cell_cm, metrics=self.font_metrics)

    def page_size_cells(self) -> tuple[float, float]:
        """Named page size in cells (A4 etc.); ``custom`` returns (0, 0)."""
        key = str(self.page)
        size = PAGE_SIZES_CM.get(key) or PAGE_SIZES_CM.get(key.lower())
        if not size:
            return (0.0, 0.0)
        return (size[0] / max(self.cell_cm, 1e-9),
                size[1] / max(self.cell_cm, 1e-9))

    def replaced(self, **changes: Any) -> "StyleSpec":
        return replace(self, **changes)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "StyleSpec":
        """Build a StyleSpec from a plain mapping (unknown keys are ignored)."""
        known = {name for name in cls.__dataclass_fields__  # type: ignore[attr-defined]
                 if name != "title_block"}
        values = {key: data[key] for key in known if key in data}
        if "title_block" in data:
            values["title_block"] = dict(data.get("title_block") or {})
        return cls(**values)

    def as_dict(self) -> dict[str, Any]:
        return {
            "theme": self.theme, "page": self.page, "grid": self.grid,
            "font_family": self.font_family, "font_size_pt": self.font_size_pt,
            "wire_width_pt": self.wire_width_pt,
            "symbol_width_pt": self.symbol_width_pt,
            "frame_width_pt": self.frame_width_pt,
            "junction_radius": self.junction_radius,
            "frame": self.frame, "margin": self.margin,
            "cell_cm": self.cell_cm, "font_metrics": self.font_metrics,
            "title_block": dict(self.title_block),
            "size_cell": round(self.size_cell, 6),
            "wire_width_cell": round(self.wire_width_cell, 6),
            "symbol_width_cell": round(self.symbol_width_cell, 6),
        }


def _pick(config: Mapping[str, Any], styles: Mapping[str, Any], key: str,
          default: Any) -> Any:
    if config.get(key) is not None:
        return config[key]
    if styles.get(key) is not None:
        return styles[key]
    return default


def resolve_style(styles: object, config: Mapping[str, Any] | None = None) -> StyleSpec:
    """Merge ``DesignIR.styles``/``PageSpec`` + render config into a StyleSpec."""
    cfg = dict(config or {})
    raw = styles if styles is not None else {}
    style_map: dict[str, Any] = {}
    if isinstance(raw, Mapping):
        style_map = dict(raw)
    elif raw is not None:
        for key in ("theme", "page", "grid", "font_family", "font_size_pt",
                    "wire_width_pt", "symbol_width_pt", "frame_width_pt",
                    "junction_radius", "frame", "margin", "cell_cm",
                    "font_metrics"):
            value = _attr(raw, key, None)
            if value is not None:
                style_map[key] = value
        tb = _attr(raw, "title_block", None)
        if isinstance(tb, Mapping):
            style_map["title_block"] = dict(tb)
    theme = str(_pick(cfg, style_map, "theme", "textbook") or "textbook").lower()
    if theme not in STYLE_PRESETS:
        theme = "textbook"
    preset = dict(STYLE_PRESETS[theme])
    preset.setdefault("cell_cm", 1.0)
    preset.setdefault("font_metrics", "auto")
    preset.setdefault("frame", "box")
    preset.setdefault("margin", 0.30)
    title_block = dict(preset.get("title_block") or {})
    title_block.update(dict(style_map.get("title_block") or {}))
    title_block.update(dict(cfg.get("title_block") or {}))
    values: dict[str, Any] = {}
    for key in ("page", "grid", "font_family", "font_size_pt", "wire_width_pt",
                "symbol_width_pt", "frame_width_pt", "junction_radius", "frame",
                "margin", "cell_cm", "font_metrics"):
        values[key] = _pick(cfg, style_map, key, preset[key])
    # Frame defaults to the theme's frame when neither input says otherwise.
    if cfg.get("frame") is None and style_map.get("frame") is None:
        values["frame"] = preset["frame"]
    page = values["page"]
    if isinstance(page, Mapping):
        # Custom page dict is handled by the scene/page normaliser.
        page = "custom"
    try:
        cell_cm = float(values["cell_cm"])
    except (TypeError, ValueError):
        cell_cm = 1.0
    if cell_cm <= 0:
        cell_cm = 1.0
    for key in ("font_size_pt", "wire_width_pt", "symbol_width_pt",
                "frame_width_pt", "junction_radius", "margin", "grid"):
        try:
            values[key] = float(values[key])
        except (TypeError, ValueError):
            values[key] = float(preset[key])
    return StyleSpec(theme=theme, page=str(page), title_block=title_block,
                     cell_cm=cell_cm, **{k: values[k] for k in
                     ("grid", "font_family", "font_size_pt", "wire_width_pt",
                      "symbol_width_pt", "frame_width_pt", "junction_radius",
                      "frame", "margin", "font_metrics")})


__all__ = ["PT_PER_CM", "PAGE_SIZES_CM", "STYLE_PRESETS", "StyleSpec", "resolve_style"]
