#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Per-page global annotations for schematic v3 (contract §3).

The label solver owns the *text* of every page-level element (page number,
sheet title, title-block fields, port names) so that all backends receive the
same annotation geometry.  The renderer only draws frame lines/boxes and port
arrow glyphs around those anchors.

Layout is theme aware (``exam | textbook | datasheet``) and y-axis aware
(``up`` / ``down``).  All coordinates are page-space cells:
origin bottom-left for ``y_axis='up'`` and top-left for ``y_axis='down'``,
matching ``PageIR`` / ``LabeledIR``.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from ..geometry import Rect
from .metrics import TEXT_PAD_X_EM, TextStyle, text_size, text_width_em

THEMES = ("exam", "textbook", "datasheet")

# Band heights in em (multiplied by the resolved font size in cells).
_BAND_EM = {
    "exam": {"header": 2.6, "footer": 1.6, "title_block_w": 6.4, "title_block_h": 4.6},
    "textbook": {"header": 1.9, "footer": 1.4, "title_block_w": 6.2, "title_block_h": 4.2},
    "datasheet": {"header": 1.5, "footer": 1.2, "title_block_w": 5.8, "title_block_h": 3.8},
    "none": {"header": 0.0, "footer": 0.0, "title_block_w": 0.0, "title_block_h": 0.0},
}


@dataclass(frozen=True)
class PageLayout:
    """Resolved page bands for one page (coordinates in page cells)."""

    w: float
    h: float
    margin: float
    frame: str
    y_axis: str
    header: Rect
    footer: Rect
    title_block: Rect | None
    content: Rect
    size_cell: float = 0.35

    def as_dict(self) -> dict[str, Any]:
        return {
            "w": round(self.w, 6), "h": round(self.h, 6),
            "margin": round(self.margin, 6), "frame": self.frame,
            "y_axis": self.y_axis,
            "header": _rect_dict(self.header),
            "footer": _rect_dict(self.footer),
            "title_block": _rect_dict(self.title_block) if self.title_block else None,
            "content": _rect_dict(self.content),
            "size_cell": round(self.size_cell, 6),
        }


def _rect_dict(rect: Rect) -> list[float]:
    return [round(float(v), 6) for v in rect.as_tuple()]


def _attr(obj: object, name: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _theme_of(page: Mapping[str, Any], theme: str | None) -> str:
    raw = theme or _attr(page, "theme") or _attr(page, "frame") or "textbook"
    key = str(raw).strip().lower()
    if key == "none":
        return "none"
    if key == "box":
        return "textbook"
    return key if key in THEMES else "textbook"


def _page_size(page: Mapping[str, Any], default: tuple[float, float] = (12.0, 16.0)) -> tuple[float, float]:
    w = float(_attr(page, "w", 0.0) or 0.0)
    h = float(_attr(page, "h", 0.0) or 0.0)
    if w <= 0 or h <= 0:
        w, h = default
    return w, h


def _band_rect(height: float, margin: float, width: float,
               y_axis: str, page_h: float) -> Rect:
    """Rect for a band anchored at the *visual top* of the page."""
    if y_axis == "up":
        y1 = page_h - margin
        y0 = y1 - height
    else:
        y0 = margin
        y1 = margin + height
    return Rect(margin, y0, width - margin, y1)


def _bottom_rect(band_h: float, margin: float, width: float,
                 y_axis: str, page_h: float) -> Rect:
    """Rect for a band anchored at the *visual bottom* of the page."""
    if y_axis == "up":
        return Rect(margin, margin, width - margin, margin + band_h)
    return Rect(margin, page_h - margin - band_h, width - margin, page_h - margin)


def resolve_page_layout(page: Mapping[str, Any], style: TextStyle | None = None,
                        theme: str | None = None) -> PageLayout:
    """Resolve the frame/header/footer/title-block bands for one page."""
    text_style = style or TextStyle()
    w, h = _page_size(page)
    margin = float(_attr(page, "margin", 0.30) or 0.30)
    margin = max(0.0, min(margin, min(w, h) * 0.45))
    y_axis = str(_attr(page, "page_y_axis", _attr(page, "y_axis", "up")) or "up").lower()
    if y_axis not in ("up", "down"):
        y_axis = "up"
    frame_raw = str(_attr(page, "frame", "") or "").strip().lower()
    theme_key = _theme_of(page, theme)
    if frame_raw in ("none", "box", "exam"):
        frame = frame_raw
    else:
        frame = {"exam": "exam", "textbook": "box", "datasheet": "box",
                 "none": "none"}.get(theme_key, "box")
    if frame == "none":
        theme_key = "none"
    spec = _BAND_EM.get(theme_key, _BAND_EM["textbook"])
    size_cell = max(float(text_style.size_cell), 0.05)
    header_h = spec["header"] * size_cell
    footer_h = spec["footer"] * size_cell
    if frame == "exam":
        # Exam paper: a real header/footer band inside the border.
        header = (_band_rect(header_h, margin, w, y_axis, h)
                  if header_h > 0 else Rect(0.0, 0.0, 0.0, 0.0))
        footer = (_bottom_rect(footer_h, margin, w, y_axis, h)
                  if footer_h > 0 else Rect(0.0, 0.0, 0.0, 0.0))
    else:
        # Box / datasheet: header and footer live in the page margin band,
        # *outside* the drawing frame, so page-level text can never cover the
        # schematic content (the frame band is not usable content).
        if frame == "none":
            header = Rect(0.0, 0.0, 0.0, 0.0)
            footer = Rect(0.0, 0.0, 0.0, 0.0)
        elif y_axis == "up":
            header = Rect(margin, h - margin, w - margin, h)
            footer = Rect(margin, 0.0, w - margin, margin)
        else:
            header = Rect(margin, 0.0, w - margin, margin)
            footer = Rect(margin, h - margin, w - margin, h)
    title_block: Rect | None = None
    title_raw = _attr(page, "title_block", None)
    title_fields = ({str(key): str(value).strip()
                     for key, value in dict(title_raw).items()
                     if str(value).strip()}
                    if isinstance(title_raw, Mapping) else {})
    # A title-only dict is a document header, not an engineering title block;
    # only a dict with real block fields reserves space at the page bottom.
    title_active = bool(set(title_fields) - {"title"})
    if title_active and frame != "none" and theme_key != "exam":
        tb_w = min(w - 2 * margin,
                   max(spec["title_block_w"] * size_cell, 0.42 * w))
        tb_h = max(spec["title_block_h"] * size_cell, 3.4 * size_cell)
        if tb_h > (h - 2 * margin) * 0.42:
            tb_h = max((h - 2 * margin) * 0.42, 3.4 * size_cell)
        tb_pad = min(0.08, margin * 0.2)
        if y_axis == "up":
            title_block = Rect(w - margin - tb_w, margin + tb_pad,
                               w - margin, margin + tb_pad + tb_h)
        else:
            title_block = Rect(w - margin - tb_w, h - margin - tb_pad - tb_h,
                               w - margin, h - margin - tb_pad)
    if frame == "exam":
        if y_axis == "up":
            content = Rect(margin, margin + footer_h, w - margin,
                           h - margin - header_h)
        else:
            content = Rect(margin, margin + header_h, w - margin,
                           h - margin - footer_h)
    else:
        content = Rect(margin, margin, w - margin, h - margin)
        if title_block is not None:
            if y_axis == "up":
                content = Rect(content.x0, title_block.y1, content.x1, content.y1)
            else:
                content = Rect(content.x0, content.y0, content.x1, title_block.y0)
    if content.x1 <= content.x0 or content.y1 <= content.y0:
        content = Rect(margin, margin, w - margin, h - margin)
    return PageLayout(w=w, h=h, margin=margin, frame=frame, y_axis=y_axis,
                      header=header, footer=footer, title_block=title_block,
                      content=content, size_cell=size_cell)


def _place(top_offset: float, left_offset: float, layout: PageLayout,
           anchor: str = "start", extra_y: float = 0.0) -> tuple[float, float]:
    """Page coordinate for an offset from the page's visual top-left."""
    x = layout.margin + left_offset
    if layout.y_axis == "up":
        y = layout.h - layout.margin - top_offset - extra_y
    else:
        y = layout.margin + top_offset - extra_y
    if anchor == "end":
        x = layout.w - layout.margin - left_offset
    elif anchor == "middle":
        x = layout.w / 2.0
    return x, y


def _line_height(layout: PageLayout) -> float:
    return layout.size_cell * 1.35


def _fit_size(text: str, max_width: float, style: TextStyle,
              max_size: float) -> float:
    """Largest font size (cells) at which *text* fits in *max_width* cells."""
    if max_width <= 0 or not text:
        return max(max_size, 0.05)
    width_em = text_width_em(text, style.family, style.metrics) + 2.0 * TEXT_PAD_X_EM
    if width_em <= 0:
        return max(max_size, 0.05)
    return max(min(max_size, max_width / width_em), 0.08)


def _ascii_text(text: str) -> bool:
    """True when *text* can be typeset by the offline TeX distribution."""
    return all(ord(char) < 128 for char in str(text))


def _annotation(role: str, text: str, x: float, y: float,
                layout: PageLayout, *, anchor: str = "start",
                weight: str = "normal", font_role: str = "annotation",
                size_cell: float | None = None,
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": "annot:%s" % role,
        "role": role,
        "font_role": font_role,
        "text": str(text),
        "x": round(float(x), 6),
        "y": round(float(y), 6),
        "anchor": anchor,
        "font_weight": weight,
        "size_cell": round(float(size_cell if size_cell is not None else layout.size_cell), 6),
    }
    if extra:
        item.update(extra)
    return item


def page_number_text(index: int, total: int, theme: str,
                     config: Mapping[str, Any] | None = None) -> str:
    """Theme page-number format; ASCII by default (offline TeX has no CJK)."""
    cfg = dict(config or {})
    template = cfg.get("page_number_format")
    if template:
        try:
            return str(template).format(page=index, total=total)
        except (KeyError, IndexError, ValueError):
            return str(template)
    if theme == "exam":
        return "Page %d / %d" % (index, total)
    if theme == "datasheet":
        return "Page %d of %d" % (index, total)
    return "- %d -" % index


def build_page_annotations(page: Mapping[str, Any],
                           style: TextStyle | None = None,
                           config: Mapping[str, Any] | None = None,
                           *, index: int = 1, total: int = 1,
                           theme: str | None = None) -> list[dict[str, Any]]:
    """Return every page-level text annotation for *page* (stable order)."""
    cfg = dict(config or {})
    layout = resolve_page_layout(page, style, theme=theme)
    theme_key = _theme_of(page, theme)
    annotations: list[dict[str, Any]] = []
    title_block = dict(_attr(page, "title_block", None) or {})
    line = _line_height(layout)

    # ---- title / header -------------------------------------------------
    title_fields = {str(key): str(value).strip()
                    for key, value in title_block.items()
                    if str(value).strip()}
    title = str(title_fields.get("title") or cfg.get("title") or "").strip()
    # Offline TeX has no CJK font package; page text that cannot be typeset is
    # omitted here so the loud TikZ failure never becomes a broken product.
    if title and not _ascii_text(title):
        title = ""
    if layout.frame == "exam" and layout.header.height > 0:
        if title:
            annotations.append(_annotation(
                "title", title, *_place(0.55 * line, 0, layout, "middle"),
                layout, anchor="middle", weight="bold", font_role="title"))
        if cfg.get("exam_header_fields", True):
            name_field = str(title_block.get("name") or "").strip() or "____________"
            id_field = str(title_block.get("id") or "").strip() or "____________"
            score_field = str(title_block.get("score") or "").strip() or "______"
            left = "Name: %s    ID: %s" % (name_field, id_field)
            right = "Score: %s" % score_field
            annotations.append(_annotation(
                "exam_fields", left, *_place(1.55 * line, 0, layout, "start"),
                layout))
            annotations.append(_annotation(
                "exam_score", right, *_place(1.55 * line, 0, layout, "end"),
                layout, anchor="end"))
    elif layout.frame != "none" and layout.header.height > 0:
        # No implicit "Sheet: main" header: it collides with the top rail on
        # dense pages.  A header is drawn only when the caller supplied a title,
        # and it is centred inside the margin-band header (never over content).
        if title:
            header_size = _fit_size(
                title, layout.w - 2 * layout.margin, style or TextStyle(),
                min(layout.size_cell, layout.header.height * 0.74 / 1.08))
            if layout.y_axis == "up":
                header_y = layout.h - layout.header.height * 0.5
            else:
                header_y = layout.header.height * 0.5
            annotations.append(_annotation(
                "title", title, layout.margin, header_y, layout,
                weight="bold", font_role="title", size_cell=header_size))

    # ---- title block fields (textbook / datasheet) ----------------------
    if layout.title_block is not None:
        rows = [
            ("title", title),
            ("sheet", ("Sheet: %s" % str(title_block.get("sheet")).strip())
             if title_block.get("sheet") else ""),
            ("author", str(title_block.get("author") or "")),
            ("date", str(title_block.get("date") or "")),
            ("rev", str(title_block.get("rev") or "").strip()),
        ]
        block = layout.title_block
        row_h = block.height / max(len(rows), 1)
        captions = {"title": "Title", "sheet": "Sheet", "author": "Author",
                    "date": "Date", "rev": "Rev"}
        for row, (_role, text) in enumerate(rows):
            if not text or not _ascii_text(text):
                continue
            if layout.y_axis == "up":
                y = block.y1 - (row + 0.5) * row_h
            else:
                y = block.y0 + (row + 0.5) * row_h
            annotations.append(_annotation(
                "titleblock_%s" % _role, text,
                block.x0 + block.width * 0.24 + 0.10, y,
                layout, font_role="titleblock",
                size_cell=_fit_size(text, block.width * 0.76 - 0.18,
                                    style or TextStyle(),
                                    layout.size_cell * 0.82)))
            annotations.append(_annotation(
                "titleblock_caption_%s" % _role, captions.get(_role, ""),
                block.x0 + 0.08, y, layout, font_role="titleblock",
                size_cell=layout.size_cell * 0.62))

    # ---- footer / page number ------------------------------------------
    footer_text = page_number_text(index, total, theme_key, cfg)
    if layout.footer.height > 0 or layout.frame == "none":
        if layout.footer.height > 0:
            if layout.y_axis == "up":
                y = layout.footer.y0 + layout.footer.height * 0.45
            else:
                y = layout.footer.y1 - layout.footer.height * 0.45
        else:
            y = layout.margin * 0.55 if layout.y_axis == "up" else layout.h - layout.margin * 0.55
        anchor = "middle"
        x = layout.w / 2.0
        if layout.frame != "none":
            anchor = "end"
            x = layout.w - layout.margin
        footer_size = layout.size_cell
        if layout.footer.height > 0:
            footer_size = _fit_size(footer_text,
                                    layout.w - 2 * layout.margin,
                                    style or TextStyle(),
                                    min(layout.size_cell,
                                        layout.footer.height * 0.74 / 1.08))
        annotations.append(_annotation(
            "page_number", footer_text, x, y, layout, anchor=anchor,
            font_role="page-number", size_cell=footer_size))

    # ---- ports ----------------------------------------------------------
    ports = [_port_dict(port) for port in (_attr(page, "ports", None) or [])]
    for slot in port_slots(ports, layout, cfg):
        annotations.append(_annotation(
            "port:%s" % slot["name"], slot["name"], slot["text_x"],
            slot["text_y"], layout, anchor=slot["anchor"],
            font_role="port",
            size_cell=layout.size_cell * float(slot.get("size_scale", 1.0)),
            extra={"port": slot["name"], "side": slot["side"],
                   "direction": slot["direction"], "net": slot["net"]}))

    annotations.sort(key=lambda item: item["id"])
    return annotations


def _port_dict(port: Any) -> dict[str, Any]:
    return {
        "name": str(_attr(port, "name", "") or ""),
        "net": str(_attr(port, "net", "") or ""),
        "direction": str(_attr(port, "direction", "passive") or "passive").lower(),
        "side": str(_attr(port, "side", "") or "").lower(),
    }


def port_slots(ports: Iterable[Mapping[str, Any]], layout: PageLayout,
               config: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
    """Evenly spread ports along page sides; returns arrow anchor + text anchor.

    ``port_labels_outside`` puts the port name in the page margin instead of
    inside the drawing frame.  Native digital pages use it so an input name can
    never sit on top of the first gate's pins; the wider margin is supplied by
    the caller (see ``schc.api``).
    """
    cfg = dict(config or {})
    outside = bool(cfg.get("port_labels_outside", False))
    groups: dict[str, list[dict[str, Any]]] = {"left": [], "right": [], "top": [], "bottom": []}
    counter = 0
    for port in ports:
        item = _port_dict(port)
        if not item.get("name"):
            continue
        side = str(item.get("side") or "").lower()
        if side not in groups:
            direction = str(item.get("direction") or "").lower()
            if direction in ("in", "input"):
                side = "left"
            elif direction in ("out", "output"):
                side = "right"
            elif direction in ("bidir", "bidirectional", "input_output", "inout"):
                side = "right"
            else:
                side = "left" if counter % 2 == 0 else "right"
        groups[side].append(dict(item))
        counter += 1
    slots: list[dict[str, Any]] = []
    for side in ("left", "right", "top", "bottom"):
        items = sorted(groups[side], key=lambda item: str(item.get("name", "")))
        if not items:
            continue
        for position, port in enumerate(items):
            frac = (position + 1.0) / (len(items) + 1.0)
            size_scale = 1.0
            if side in ("left", "right"):
                y = layout.margin + frac * (layout.h - 2 * layout.margin)
                x = layout.margin if side == "left" else layout.w - layout.margin
                if outside:
                    text_x = (layout.margin * 0.50 if side == "left"
                              else layout.w - layout.margin * 0.50)
                    anchor = "middle"
                    size_scale = 0.86
                    # Right-side port leads often run along the frame border;
                    # put a low output name below the arrow so the lead cannot
                    # cross it, while high ports keep the label on the arrow.
                    if side == "right" and y < layout.h / 2.0:
                        text_y = y - 0.28
                    else:
                        text_y = y
                else:
                    text_x = x + 0.18 if side == "left" else x - 0.18
                    anchor = "start" if side == "left" else "end"
                    text_y = y
            else:
                x = layout.margin + frac * (layout.w - 2 * layout.margin)
                if layout.y_axis == "up":
                    y = layout.margin if side == "bottom" else layout.h - layout.margin
                else:
                    y = layout.h - layout.margin if side == "bottom" else layout.margin
                if outside:
                    text_y = (layout.margin * 0.50 if side == "bottom"
                              else layout.h - layout.margin * 0.50)
                    size_scale = 0.86
                elif layout.y_axis == "up":
                    text_y = (layout.content.y0 + 0.18 if side == "bottom"
                              else layout.content.y1 - 0.18)
                else:
                    text_y = (layout.content.y1 - 0.18 if side == "bottom"
                              else layout.content.y0 + 0.18)
                text_x = x
                anchor = "middle"
            slots.append({
                "name": str(port.get("name", "")),
                "net": str(port.get("net", "")),
                "direction": str(port.get("direction", "passive")),
                "side": side,
                "x": round(x, 6), "y": round(y, 6),
                "text_x": round(text_x, 6), "text_y": round(text_y, 6),
                "anchor": anchor, "size_scale": size_scale,
            })
    slots.sort(key=lambda item: (item["side"], item["name"]))
    return slots


def content_rect(page: Mapping[str, Any], style: TextStyle | None = None,
                 theme: str | None = None) -> Rect:
    """Content rectangle the label solver must keep text inside."""
    return resolve_page_layout(page, style, theme=theme).content


def annotate_page(page: Mapping[str, Any], style: TextStyle | None = None,
                  config: Mapping[str, Any] | None = None, *, index: int = 1,
                  total: int = 1, theme: str | None = None) -> list[dict[str, Any]]:
    """Alias of :func:`build_page_annotations` (public per-page annotation API)."""
    return build_page_annotations(page, style, config, index=index, total=total,
                                  theme=theme)


def annotation_rects(annotations: Iterable[Mapping[str, Any]],
                     style: TextStyle) -> list[tuple[str, Rect]]:
    """Bounding rectangles of page annotations (for overlap diagnostics)."""
    out: list[tuple[str, Rect]] = []
    for item in annotations:
        factor = float(item.get("size_cell") or style.size_cell) / max(style.size_cell, 1e-9)
        width, height = text_size(str(item.get("text", "")), style)
        width *= factor
        height *= factor
        x, y = float(item["x"]), float(item["y"])
        anchor = str(item.get("anchor", "start"))
        if anchor == "middle":
            x0 = x - width / 2
        elif anchor == "end":
            x0 = x - width
        else:
            x0 = x
        out.append((str(item.get("id", "")), Rect(x0, y - height / 2,
                                                   x0 + width, y + height / 2)))
    return out


__all__ = ["PageLayout", "THEMES", "annotate_page", "build_page_annotations",
           "content_rect", "page_number_text", "port_slots",
           "resolve_page_layout", "annotation_rects"]
