#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Page-aware view over Placement / Routed / Labeled IRs (v3 contract §3).

v3 compiles every figure through ``PageIR``; a single-page sheet is the
``pages=[one]`` special case.  The per-pass IRs in the repository carry page
metadata in different places and in slightly different shapes:

    placement["pages"]  [{id, sheet, w, h, refs?, bands?, bounds?, overflow?}]
    routed["pages"]     same + wires/junctions/opens carry a "page" field
    labeled["pages"]    same + labels (owner based) + ports
    PageIR (v3)         {id, sheet, w, h, margin, frame, title_block,
                         number?, total?, ports?, poses?, wires?, ...}

This module normalises all of them into :class:`PageMap` /
:class:`PageView`, so the rule modules (``page_gate``) never parse raw pass
dicts themselves.  It never mutates the input.

The normaliser is deliberately forgiving about *missing* page metadata: a
figure with no ``pages`` key is treated as the single-page special case (the
contract's own definition).  When a figure declares several pages but a pass
did not classify an object, the object is recorded in ``PageMap.unassigned``
and ``complete`` becomes false -- the gate reports it instead of guessing.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .. import ir
from ..geometry import Point, Rect
from . import model

#: Page sizes are cells; a page smaller than this cannot hold a schematic.
MIN_PAGE_CELL = 1.0


def _num(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out


def _mapping(value: Any) -> dict[str, Any]:
    """Accept a dict, an object with ``as_dict()``, or a PageIR dataclass."""
    if isinstance(value, Mapping):
        return dict(value)
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        try:
            data = as_dict()
            if isinstance(data, Mapping):
                return dict(data)
        except Exception:  # noqa: BLE001 - fall back to the dataclass fields
            pass
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {field.name: getattr(value, field.name)
                for field in dataclasses.fields(value)}
    return {}


def _port_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    as_dict = getattr(value, "as_dict", None)
    if callable(as_dict):
        try:
            data = as_dict()
            if isinstance(data, Mapping):
                return dict(data)
        except Exception:  # noqa: BLE001
            pass
    return {}


def _refs_of(item: Mapping[str, Any]) -> tuple[tuple[str, ...], bool]:
    """Declared component refs of one page entry (PageIR or v2 page dict)."""
    raw = item.get("refs")
    if isinstance(raw, (list, tuple)) and raw:
        return (tuple(sorted(str(r.get("ref") if isinstance(r, Mapping) else r)
                             for r in raw)), True)
    comps = item.get("components")
    if isinstance(comps, (list, tuple)) and comps:
        refs = []
        for comp in comps:
            ref = (comp.get("ref") if isinstance(comp, Mapping)
                   else getattr(comp, "ref", None))
            if ref:
                refs.append(str(ref))
        if refs:
            return (tuple(sorted(set(refs))), True)
    poses = item.get("poses")
    if isinstance(poses, Mapping) and poses:
        return (tuple(sorted(str(ref) for ref in poses)), True)
    return ((), False)


def _page_id(item: Mapping[str, Any], sheet: str, index: int) -> str:
    raw = item.get("id") or item.get("page_id")
    if raw:
        return str(raw)
    number = item.get("number")
    if number is not None:
        try:
            return "%s:p%d" % (sheet, int(number))
        except (TypeError, ValueError):
            pass
    return "%s:p%d" % (sheet, index + 1)


def _page_number(item: Mapping[str, Any], page_id: str, index: int) -> int | None:
    for key in ("number", "page_number", "page"):
        value = item.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return int(value)
    raw = str(item.get("id") or "")
    tail = raw.rsplit("p", 1)[-1] if "p" in raw else ""
    if tail.isdigit():
        return int(tail)
    return index + 1


def _sheet_size(place: Mapping[str, Any], route: Mapping[str, Any],
                sheet_id: str) -> tuple[float, float] | None:
    merged = dict(place.get("sheet_sizes") or {})
    merged.update(dict(route.get("sheet_sizes") or {}))
    if not merged:
        return None
    item = merged.get(sheet_id) or merged.get("main")
    if not item:
        return None
    try:
        if isinstance(item, Mapping):
            w, h = float(item.get("w", 0.0)), float(item.get("h", 0.0))
        else:
            w, h = float(item[0]), float(item[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (w, h) if w > 0 and h > 0 else None


def _size_of(item: Mapping[str, Any], sheet_size: tuple[float, float] | None
             ) -> tuple[float, float]:
    w = _num(item.get("w"))
    h = _num(item.get("h"))
    if w <= 0 or h <= 0:
        w_cm, h_cm = _num(item.get("w_cm")), _num(item.get("h_cm"))
        cell = _num(item.get("cell_cm"), 0.0)
        if w_cm > 0 and h_cm > 0 and cell > 0:
            w, h = w_cm / cell, h_cm / cell
    if (w <= 0 or h <= 0) and sheet_size:
        w, h = sheet_size
    if w <= 0 or h <= 0:
        w = h = 10.0
    return round(w, 6), round(h, 6)


@dataclass
class PageView:
    """One normalised page (page-local coordinates, cells)."""

    id: str
    sheet: str
    index: int
    w: float
    h: float
    margin: float = 0.3
    frame: str = "none"
    title_block: dict[str, Any] = field(default_factory=dict)
    number: int | None = None
    total: int | None = None
    refs: tuple[str, ...] = ()
    refs_declared: bool = False
    wires: list[dict[str, Any]] = field(default_factory=list)
    junctions: list[dict[str, Any]] = field(default_factory=list)
    labels: list[dict[str, Any]] = field(default_factory=list)
    net_labels: list[dict[str, Any]] = field(default_factory=list)
    ports: list[dict[str, Any]] = field(default_factory=list)
    opens: list[dict[str, Any]] = field(default_factory=list)
    poses: dict[str, Any] = field(default_factory=dict)
    source: str = "synthesized"
    raw: dict[str, Any] = field(default_factory=dict)

    # -- geometry ---------------------------------------------------------
    def rect(self) -> Rect:
        return Rect(0.0, 0.0, float(self.w), float(self.h))

    def content_rect(self) -> Rect:
        m = max(0.0, min(float(self.margin), min(self.w, self.h) / 2.0 - 1e-6))
        return Rect(m, m, float(self.w) - m, float(self.h) - m)

    def contains(self, x: float, y: float, tol: float = 1e-6) -> bool:
        return (-tol <= float(x) <= self.w + tol
                and -tol <= float(y) <= self.h + tol)

    def contains_point(self, point: Point, tol: float = 1e-6) -> bool:
        return self.contains(point.x, point.y, tol)

    def is_multi(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        """Normalised PageIR-shaped dict (safe for sidecar / render)."""
        return {
            "id": self.id, "sheet": self.sheet,
            "w": self.w, "h": self.h, "unit": "cell",
            "margin": self.margin, "frame": self.frame,
            "title_block": dict(self.title_block),
            "number": self.number, "total": self.total,
            "refs": list(self.refs),
            "ports": [dict(p) for p in self.ports],
            "poses": {ref: dict(pose) for ref, pose in self.poses.items()},
        }


@dataclass
class PageMap:
    pages: list[PageView]
    page_of: dict[str, str]
    source: str
    multi: bool
    issues: list[str] = field(default_factory=list)
    unassigned_refs: list[str] = field(default_factory=list)
    unassigned_wires: list[int] = field(default_factory=list)
    unassigned_labels: list[str] = field(default_factory=list)
    port_nets: set[str] = field(default_factory=set)
    design_ports: list[dict[str, Any]] = field(default_factory=list)
    page_specs: list[dict[str, Any]] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return not (self.unassigned_refs or self.unassigned_wires
                    or self.unassigned_labels)

    @property
    def by_id(self) -> dict[str, PageView]:
        return {page.id: page for page in self.pages}

    def page(self, page_id: str) -> PageView | None:
        for page in self.pages:
            if page.id == page_id:
                return page
        return None

    def sheets(self) -> list[str]:
        seen: list[str] = []
        for page in self.pages:
            if page.sheet not in seen:
                seen.append(page.sheet)
        return seen

    def status(self) -> str:
        if not self.pages:
            return "invalid"
        return "complete" if self.complete else "partial"

    def stats(self) -> dict[str, Any]:
        return {
            "pages": len(self.pages),
            "source": self.source,
            "multi_page": self.multi,
            "sheets": self.sheets(),
            "complete": self.complete,
            "components": sum(len(p.refs) for p in self.pages),
            "wires": sum(len(p.wires) for p in self.pages),
            "labels": sum(len(p.labels) for p in self.pages),
            "net_labels": sum(len(p.net_labels) for p in self.pages),
            "ports": sum(len(p.ports) for p in self.pages),
            "unassigned_components": len(self.unassigned_refs),
            "unassigned_wires": len(self.unassigned_wires),
            "unassigned_labels": len(self.unassigned_labels),
            "issues": len(self.issues),
        }


# ---------------------------------------------------------------------------
# attribution helpers
# ---------------------------------------------------------------------------
def _wire_page(wire: Mapping[str, Any], pmap_pages: Sequence[PageView]
               ) -> str | None:
    raw = wire.get("page") or wire.get("page_id")
    if raw:
        return str(raw)
    if len(pmap_pages) == 1:
        return pmap_pages[0].id
    pts = [Point(float(p[0]), float(p[1])) for p in wire.get("points") or []
           if isinstance(p, (list, tuple)) and len(p) >= 2]
    if not pts:
        return None
    hits = [page.id for page in pmap_pages
            if all(page.contains_point(p, tol=1e-6) for p in pts)]
    return hits[0] if len(hits) == 1 else None


def _jump_page(item: Mapping[str, Any], pages: Sequence[PageView]) -> str | None:
    raw = item.get("page") or item.get("page_id")
    if raw:
        return str(raw)
    if len(pages) == 1:
        return pages[0].id
    try:
        x, y = float(item.get("x", 0.0)), float(item.get("y", 0.0))
    except (TypeError, ValueError):
        return None
    hits = [page.id for page in pages if page.contains(x, y, tol=1e-6)]
    return hits[0] if len(hits) == 1 else None


def _label_page(label: Mapping[str, Any], pages: Sequence[PageView],
                page_of: Mapping[str, str]) -> str | None:
    raw = label.get("page") or label.get("page_id")
    if raw:
        return str(raw)
    owner = label.get("owner")
    if owner is not None and str(owner) in page_of:
        return page_of[str(owner)]
    if len(pages) == 1:
        return pages[0].id
    try:
        x, y = float(label.get("x", 0.0)), float(label.get("y", 0.0))
    except (TypeError, ValueError):
        return None
    hits = [page.id for page in pages if page.contains(x, y, tol=1e-6)]
    return hits[0] if len(hits) == 1 else None


def _net_label_page(label: Mapping[str, Any], net: str,
                    pages: Sequence[PageView], net_page_map: Mapping[str, set[str]],
                    notes: list[str] | None = None) -> str | None:
    raw = label.get("page") or label.get("page_id")
    if raw:
        return str(raw)
    if len(pages) == 1:
        return pages[0].id
    candidates = net_page_map.get(net) or set()
    if len(candidates) == 1:
        return next(iter(candidates))
    try:
        x, y = float(label.get("x", 0.0)), float(label.get("y", 0.0))
    except (TypeError, ValueError):
        return None
    hits = [page for page in pages if page.contains(x, y, tol=1e-6)]
    if not hits:
        return None
    if len(hits) == 1:
        return hits[0].id
    # Ambiguous (typically a rail net crossing pages): the label pass ran on
    # one global page, so its coordinates are valid on every containing page.
    # Attribute deterministically to the smallest page and record a note so
    # the page gate can report the v2 single-page label pass as a warning.
    hits.sort(key=lambda page: (page.w * page.h, page.id))
    chosen = hits[0]
    if notes is not None:
        notes.append("net label %r is inside %d pages; attributed to the "
                     "smallest page %r (single-page label pass)"
                     % (net, len(hits), chosen.id))
    return chosen.id


# ---------------------------------------------------------------------------
# collect
# ---------------------------------------------------------------------------
def _design_ports(design: ir.Design) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for sheet in design.sheets:
        for port in sheet.ports:
            out.append({"name": port.name, "net": port.net,
                        "direction": port.direction,
                        "sheet": sheet.id})
    return out


def _sheet_of(design: ir.Design, page: Mapping[str, Any] | None,
              fallback: str) -> str:
    if page:
        raw = page.get("sheet") or page.get("sheet_id")
        if raw:
            return str(raw)
    if len(design.sheets) == 1:
        return design.sheets[0].id
    return fallback


def collect(design: ir.Design | Mapping[str, Any], placement: Any = None,
            routed: Any = None, labeled: Any = None) -> PageMap:
    """Normalise placement/routed/labeled page metadata into a :class:`PageMap`."""
    d = model.as_design(design)
    place = model.placement_dict(placement)
    route = model.routed_dict(routed)
    lab = model.labeled_dict(labeled)

    raw_pages: list[tuple[str, dict[str, Any]]] = []
    source = ""
    sources = [("labeled", lab), ("routed", route), ("placement", place)]
    design_pages = getattr(d, "pages", None)
    if isinstance(design_pages, (list, tuple)) and design_pages:
        sources.append(("design", {"pages": list(design_pages)}))
    for tag, block in sources:
        items = block.get("pages")
        if isinstance(items, (list, tuple)) and items:
            raw_pages = [(tag, _mapping(item)) for item in items
                         if _mapping(item)]
            source = tag
            break

    page_of: dict[str, str] = {}
    for block in (place, route, lab):
        raw = block.get("page_of")
        if isinstance(raw, Mapping):
            for ref, page_id in raw.items():
                if page_id:
                    page_of[str(ref)] = str(page_id)

    issues: list[str] = []

    # Component pages may also be declared on the component pose itself
    # (contract §2: ``Component.pose`` may contain ``page``).
    for sheet in d.sheets:
        for comp in sheet.components:
            pose = comp.pose
            raw_page = getattr(pose, "page", None)
            if raw_page and comp.ref not in page_of:
                page_of[comp.ref] = str(raw_page)

    if not raw_pages:
        # No page metadata anywhere: single-page special case per contract §3.
        return _collect_implicit(d, place, route, lab, page_of)

    pages: list[PageView] = []
    seen_ids: set[str] = set()
    for index, (_tag, item) in enumerate(raw_pages):
        fallback_sheet = d.sheets[0].id if d.sheets else "main"
        sheet = _sheet_of(d, item, fallback_sheet)
        page_id = _page_id(item, sheet, index)
        if page_id in seen_ids:
            issues.append("duplicate page id %r" % page_id)
            page_id = "%s#%d" % (page_id, index + 1)
        seen_ids.add(page_id)
        size = _sheet_size(place, route, sheet)
        w, h = _size_of(item, size)
        refs, refs_declared = _refs_of(item)
        if not refs_declared:
            refs = tuple(sorted(ref for ref, pid in page_of.items()
                                if pid == page_id))
        pages.append(PageView(
            id=page_id, sheet=sheet, index=index, w=w, h=h,
            margin=_num(item.get("margin"), _num((item.get("page") or {}).get("margin")
                                                 if isinstance(item.get("page"), Mapping)
                                                 else 0.3)),
            frame=str(item.get("frame") or "none"),
            title_block=dict(item.get("title_block") or {}),
            number=_page_number(item, page_id, index),
            total=int(item["total"]) if str(item.get("total") or "").isdigit() else None,
            refs=refs, refs_declared=refs_declared,
            poses={str(k): _mapping(v)
                   for k, v in (item.get("poses") or {}).items()}
            if isinstance(item.get("poses"), Mapping) else {},
            source=source, raw=dict(item)))

    page_index = {page.id: page for page in pages}

    # A single-page LabeledIR may carry a *grown* page in ``labeled["page"]``
    # (label.solve auto-fit).  The PageIR from placement is authoritative; the
    # growth is reported instead of silently widening the checked page.
    label_page = lab.get("page")
    if isinstance(label_page, Mapping) and (
            (_num(label_page.get("w")) > 0 and _num(label_page.get("h")) > 0)
            or (_num(label_page.get("w_cm")) > 0
                and _num(label_page.get("h_cm")) > 0
                and _num(label_page.get("cell_cm")) > 0)):
        lw, lh = _size_of(label_page, None)
        first = pages[0]
        if abs(lw - first.w) > 1e-6 or abs(lh - first.h) > 1e-6:
            issues.append(
                "label pass changed page size from %.2fx%.2f to %.2fx%.2f "
                "(PageIR is authoritative; labels must fit the page)"
                % (first.w, first.h, lw, lh))

    # fill refs for pages that did not declare them, using page_of / poses
    assigned_refs = {ref for page in pages for ref in page.refs}
    for raw_ref, page_id in sorted(page_of.items()):
        if raw_ref in assigned_refs:
            continue
        page = page_index.get(page_id)
        if page is None:
            continue
        page.refs = tuple(sorted(set(page.refs) | {raw_ref}))
        assigned_refs.add(raw_ref)
    # declared page refs are authoritative for page_of when no explicit map
    for page in pages:
        for ref in page.refs:
            page_of.setdefault(ref, page.id)
            assigned_refs.add(ref)

    # ---- wires ----------------------------------------------------------
    wires = [_mapping(w) for w in (lab.get("wires") or route.get("wires") or [])
             if _mapping(w)]
    page_wires: dict[str, list[dict[str, Any]]] = {}
    explicit_wires = {page.id: list(page.raw.get("wires") or []) for page in pages
                      if isinstance(page.raw.get("wires"), list)}
    unassigned_wires: list[int] = []
    net_map = _net_page_map(d, page_of)
    for wire_index, wire in enumerate(wires):
        page_id = _wire_page(wire, pages)
        if page_id is None and len(pages) > 1:
            candidates = net_map.get(str(wire.get("net") or "")) or set()
            if len(candidates) == 1:
                page_id = next(iter(candidates))
        if page_id is None and len(pages) > 1:
            unassigned_wires.append(wire_index)
            continue
        page = page_index.get(page_id or "")
        if page is None:
            unassigned_wires.append(wire_index)
            continue
        page_wires.setdefault(page_id, []).append(wire)
    if not wires:
        for page in pages:
            for wire in explicit_wires.get(page.id, []):
                if isinstance(wire, Mapping):
                    page_wires.setdefault(page.id, []).append(dict(wire))
    for page in pages:
        page.wires = page_wires.get(page.id, [])

    # ---- junctions / opens ---------------------------------------------
    for key, target, tester in (
            ("junctions", "junctions", _jump_page),
            ("opens", "opens", _jump_page)):
        raw_items = [_mapping(x) for x in (lab.get(key) or route.get(key) or [])
                     if _mapping(x)]
        buckets: dict[str, list[dict[str, Any]]] = {}
        for item in raw_items:
            page_id = tester(item, pages)
            if page_id in page_index:
                buckets.setdefault(page_id, []).append(item)
            elif len(pages) > 1:
                issues.append("unassigned %s at (%r,%r)"
                              % (key, item.get("x"), item.get("y")))
        for page in pages:
            explicit = page.raw.get(key)
            rows = buckets.get(page.id, [])
            if not rows and isinstance(explicit, list):
                rows = [dict(x) for x in explicit if isinstance(x, Mapping)]
            setattr(page, target, rows)

    # ---- labels ---------------------------------------------------------
    net_page_map = _net_page_map(d, page_of)
    labels = [_mapping(x) for x in (lab.get("labels") or []) if _mapping(x)]
    label_buckets: dict[str, list[dict[str, Any]]] = {}
    unassigned_labels: list[str] = []
    for label in labels:
        page_id = _label_page(label, pages, page_of)
        if page_id in page_index:
            label_buckets.setdefault(page_id, []).append(label)
        elif len(pages) > 1:
            unassigned_labels.append(str(label.get("owner") or label.get("text") or "?"))
    net_labels = [_mapping(x) for x in (lab.get("net_labels") or [])
                  if _mapping(x)]
    net_buckets: dict[str, list[dict[str, Any]]] = {}
    label_notes: list[str] = []
    for label in net_labels:
        page_id = _net_label_page(label, str(label.get("net") or ""), pages,
                                  net_page_map, notes=label_notes)
        if page_id in page_index:
            net_buckets.setdefault(page_id, []).append(label)
        elif len(pages) > 1:
            unassigned_labels.append("net:%s" % label.get("net"))
    issues.extend(label_notes)
    for page in pages:
        page.labels = label_buckets.get(page.id, [])
        page.net_labels = net_buckets.get(page.id, [])
        if not page.labels and isinstance(page.raw.get("labels"), (list, tuple)):
            page.labels = [_mapping(x) for x in page.raw["labels"] if _mapping(x)]
        if not page.net_labels and isinstance(page.raw.get("net_labels"),
                                              (list, tuple)):
            page.net_labels = [_mapping(x) for x in page.raw["net_labels"]
                               if _mapping(x)]

    # ---- ports ----------------------------------------------------------
    design_ports = _design_ports(d)
    global_ports = [_port_mapping(x) for x in (lab.get("ports") or [])
                    if _port_mapping(x).get("name")]
    # page-declared ports win; global labeled ports are attached by page field
    # or by the page of their net when that page is unique.
    port_buckets: dict[str, list[dict[str, Any]]] = {}
    for port in global_ports:
        page_id = port.get("page") or port.get("page_id")
        if not page_id:
            net_pages = net_page_map.get(str(port.get("net") or "")) or set()
            if len(net_pages) == 1:
                page_id = next(iter(net_pages))
        if page_id and str(page_id) in page_index:
            port_buckets.setdefault(str(page_id), []).append(port)
        elif len(pages) > 1:
            issues.append("port %r is not attached to a page" % port.get("name"))
    for page in pages:
        raw_ports = page.raw.get("ports")
        rows: list[dict[str, Any]] = []
        seen_ports: set[tuple[str, str, str]] = set()

        def _add_port(item: Any) -> None:
            entry = _port_mapping(item)
            if not entry:
                return
            key = (str(entry.get("name") or ""), str(entry.get("net") or ""),
                   str(entry.get("kind") or entry.get("direction") or ""))
            if key in seen_ports:
                return
            seen_ports.add(key)
            rows.append(entry)

        if isinstance(raw_ports, (list, tuple)):
            for item in raw_ports:
                _add_port(item)
        for item in port_buckets.get(page.id, []):
            _add_port(item)
        page.ports = rows
    port_nets = {str(p.get("net") or "") for p in design_ports + global_ports}
    for page in pages:
        for port in page.ports:
            if isinstance(port, Mapping):
                port_nets.add(str(port.get("net") or ""))
    port_nets.discard("")

    unassigned_refs = sorted(ref for ref in _all_refs(d) if ref not in page_of)
    if unassigned_refs and len(pages) > 1:
        issues.append("%d component(s) have no page: %s"
                      % (len(unassigned_refs), ", ".join(unassigned_refs[:8])))

    return PageMap(pages=pages, page_of=dict(page_of), source=source,
                   multi=len(pages) > 1, issues=issues,
                   unassigned_refs=unassigned_refs,
                   unassigned_wires=unassigned_wires,
                   unassigned_labels=unassigned_labels,
                   port_nets=port_nets, design_ports=design_ports,
                   page_specs=[page.to_dict() for page in pages])


def _all_refs(design: ir.Design) -> set[str]:
    return {comp.ref for sheet in design.sheets for comp in sheet.components}


def _net_page_map(design: ir.Design, page_of: Mapping[str, str]
                  ) -> dict[str, set[str]]:
    """``net -> {page ids}`` from the component pages of its pins."""
    out: dict[str, set[str]] = {}
    for sheet in design.sheets:
        for net in sheet.nets:
            pages: set[str] = set()
            for pin in net.pins:
                page_id = page_of.get(pin.component)
                if page_id:
                    pages.add(str(page_id))
            if pages:
                out.setdefault(net.name, set()).update(pages)
    return out


def _collect_implicit(design: ir.Design, place: Mapping[str, Any],
                      route: Mapping[str, Any], lab: Mapping[str, Any],
                      page_of: dict[str, str]) -> PageMap:
    """Single-page (or pose.page grouped) fallback when no ``pages`` exists."""
    sheets = list(design.sheets)
    multi_sheet = len(sheets) > 1
    pose_pages: dict[str, str] = {}
    for sheet in sheets:
        for comp in sheet.components:
            raw = getattr(comp.pose, "page", None)
            if raw:
                pose_pages[comp.ref] = str(raw)
    if pose_pages and len(set(pose_pages.values())) > 1:
        page_ids = sorted(set(pose_pages.values()))
        groups: dict[str, list[str]] = {pid: [] for pid in page_ids}
        for ref, pid in pose_pages.items():
            groups[pid].append(ref)
        pages: list[PageView] = []
        for index, pid in enumerate(page_ids):
            sheet = next((s.id for s in sheets
                          if any(c.ref in groups[pid] for c in s.components)),
                         sheets[0].id if sheets else "main")
            size = _sheet_size(place, route, sheet)
            w, h = size if size else (10.0, 10.0)
            pages.append(PageView(id=pid, sheet=sheet, index=index, w=w, h=h,
                                  refs=tuple(sorted(groups[pid])),
                                  refs_declared=True, source="pose"))
        wires = [_mapping(w) for w in (lab.get("wires") or route.get("wires") or [])
             if _mapping(w)]
        for wire in wires:
            pid = _wire_page(wire, pages)
            if pid:
                next(p for p in pages if p.id == pid).wires.append(wire)
        return PageMap(pages=pages, page_of={**pose_pages, **page_of},
                       source="pose", multi=True,
                       issues=["page metadata inferred from component poses"])

    if multi_sheet:
        pages = []
        for index, sheet in enumerate(sheets):
            size = _sheet_size(place, route, sheet.id)
            w, h = size if size else (10.0, 10.0)
            refs = tuple(sorted(c.ref for c in sheet.components))
            pages.append(PageView(id=sheet.id, sheet=sheet.id, index=index,
                                  w=w, h=h, refs=refs, refs_declared=True,
                                  source="sheet"))
        return PageMap(pages=pages, page_of={c.ref: s.id for s in sheets for c in s.components},
                       source="sheet", multi=True)

    sheet = sheets[0] if sheets else ir.Sheet()
    size = _sheet_size(place, route, sheet.id)
    w, h = size if size else (10.0, 10.0)
    label_page = lab.get("page")
    if isinstance(label_page, Mapping) and (
            (_num(label_page.get("w")) > 0 and _num(label_page.get("h")) > 0)
            or (_num(label_page.get("w_cm")) > 0
                and _num(label_page.get("h_cm")) > 0
                and _num(label_page.get("cell_cm")) > 0)):
        w, h = _size_of(label_page, (w, h))
    refs = tuple(sorted(c.ref for c in sheet.components))
    page = PageView(id=sheet.id, sheet=sheet.id, index=0, w=w, h=h,
                    refs=refs, refs_declared=True, source="single",
                    wires=[dict(x) for x in (lab.get("wires") or route.get("wires") or [])
                           if isinstance(x, Mapping)],
                    junctions=[dict(x) for x in (lab.get("junctions") or route.get("junctions") or [])
                               if isinstance(x, Mapping)],
                    labels=[dict(x) for x in (lab.get("labels") or [])
                            if isinstance(x, Mapping)],
                    net_labels=[dict(x) for x in (lab.get("net_labels") or [])
                                if isinstance(x, Mapping)],
                    ports=[_port_mapping(x) for x in (lab.get("ports") or [])
                           if _port_mapping(x).get("name")],
                    opens=[dict(x) for x in (lab.get("opens") or route.get("opens") or [])
                           if isinstance(x, Mapping)],
                    raw={"id": sheet.id, "sheet": sheet.id, "w": w, "h": h})
    all_of = {ref: sheet.id for ref in refs}
    design_ports = _design_ports(design)
    port_nets = {str(p.get("net") or "") for p in design_ports}
    for port in page.ports:
        if isinstance(port, Mapping):
            port_nets.add(str(port.get("net") or ""))
    port_nets.discard("")
    return PageMap(pages=[page], page_of={**all_of, **page_of},
                   source="single", multi=False, port_nets=port_nets,
                   design_ports=design_ports)


def net_page_map(design: ir.Design | Mapping[str, Any],
                 pmap: PageMap) -> dict[str, set[str]]:
    """Public ``net -> pages`` map for a design + page map."""
    return _net_page_map(model.as_design(design), pmap.page_of)


# ---------------------------------------------------------------------------
# page slicing (for per-page verification / rendering)
# ---------------------------------------------------------------------------
_SLICED_KEYS = ("components", "wires", "junctions", "labels", "net_labels",
                "opens", "ports")


def slice_labeled(labeled: Any, page: PageView, pmap: PageMap) -> dict[str, Any]:
    """Return a LabeledIR-shaped dict containing only *page*'s objects.

    Coordinates are unchanged (all pass IRs use page-local coordinates already,
    contract §3: "每页 poses 坐标相对页左下角").
    """
    lab = model.labeled_dict(labeled)
    out: dict[str, Any] = {k: v for k, v in lab.items() if k not in _SLICED_KEYS}
    refs = set(page.refs)
    components: list[dict[str, Any]] = []
    for comp in (lab.get("components") or []):
        item = _mapping(comp)
        if not item or str(item.get("ref")) not in refs:
            continue
        if str(item.get("ref")) in page.poses:
            item["pose"] = dict(page.poses[str(item.get("ref"))])
        components.append(item)
    out["components"] = components
    out["wires"] = [dict(w) for w in page.wires if isinstance(w, Mapping)]
    out["junctions"] = [dict(j) for j in page.junctions if isinstance(j, Mapping)]
    out["labels"] = [dict(x) for x in page.labels if isinstance(x, Mapping)]
    out["net_labels"] = [dict(x) for x in page.net_labels if isinstance(x, Mapping)]
    out["opens"] = [dict(x) for x in page.opens if isinstance(x, Mapping)]
    out["ports"] = [_port_mapping(x) for x in page.ports if _port_mapping(x)]
    out["page"] = page.to_dict()
    out["pages"] = [page.to_dict()]
    out["page_id"] = page.id
    return out


def per_page_payloads(labeled: Any, pmap: PageMap) -> list[tuple[PageView, dict[str, Any]]]:
    """``[(PageView, page-local LabeledIR)]`` for every page."""
    return [(page, slice_labeled(labeled, page, pmap)) for page in pmap.pages]


__all__ = [
    "MIN_PAGE_CELL", "PageView", "PageMap", "collect", "net_page_map",
    "slice_labeled", "per_page_payloads",
]