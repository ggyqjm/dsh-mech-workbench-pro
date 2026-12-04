#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Verification data model helpers.

Normalizes the JSON forms of the frozen contracts (DesignIR / Placement /
RoutedIR / LabeledIR) and resolves symbol geometry to absolute coordinates.

Only ``schc.ir``, ``schc.geometry`` and ``schc.symbols.spec`` are imported:
the verify layer must stay independent of place/route/label/render.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

from .. import ir
from ..geometry import Point, Rect
from ..symbols.spec import SymbolSpec

FOUR_ANGLES = (0, 90, 180, 270)


class VerifyError(ValueError):
    """Raised when the object handed to a verifier does not match a contract."""


# ---------------------------------------------------------------------------
# DesignIR normalization
# ---------------------------------------------------------------------------
def design_from_dict(data: Mapping[str, Any]) -> ir.Design:
    """Build an :class:`schc.ir.Design` from the JSON form of DesignIR."""
    if not isinstance(data, Mapping):
        raise VerifyError("design must be a mapping or schc.ir.Design")
    sheets: list[ir.Sheet] = []
    for sheet_data in data.get("sheets") or []:
        if not isinstance(sheet_data, Mapping):
            raise VerifyError("sheet entry is not an object")
        components: list[ir.Component] = []
        for c in sheet_data.get("components") or []:
            if not isinstance(c, Mapping) or "ref" not in c or "kind" not in c:
                raise VerifyError("component entry needs ref/kind: %r" % (c,))
            pose_data = c.get("pose") or {}
            components.append(ir.Component(
                ref=str(c["ref"]),
                kind=str(c["kind"]),
                pose=ir.Pose(x=float(pose_data.get("x", 0.0)),
                             y=float(pose_data.get("y", 0.0)),
                             rot=int(pose_data.get("rot", 0)),
                             mirror=int(pose_data.get("mirror", 0))),
                params=dict(c.get("params") or {}),
            ))
        nets: list[ir.Net] = []
        for n in sheet_data.get("nets") or []:
            if not isinstance(n, Mapping) or "name" not in n:
                raise VerifyError("net entry needs name: %r" % (n,))
            pins = [ir.PinRef.parse(str(p)) for p in n.get("pins") or []]
            nets.append(ir.Net(name=str(n["name"]), pins=pins,
                               klass=str(n.get("class") or n.get("klass") or "analog"),
                               constraints=dict(n.get("constraints") or {})))
        ports = [ir.Port(name=str(p["name"]), net=str(p["net"]),
                         direction=str(p.get("direction", "passive")))
                 for p in sheet_data.get("ports") or []]
        sheets.append(ir.Sheet(
            id=str(sheet_data.get("id", "main")),
            components=components, nets=nets, ports=ports,
            constraints=list(sheet_data.get("constraints") or [])))
    if not sheets:
        sheets = [ir.Sheet()]
    return ir.Design(sheets=sheets, styles=dict(data.get("styles") or {}),
                     version=int(data.get("version", 2)))


def as_design(value: ir.Design | Mapping[str, Any]) -> ir.Design:
    if isinstance(value, ir.Design):
        return value
    if isinstance(value, Mapping):
        return design_from_dict(value)
    raise VerifyError("design must be schc.ir.Design or a mapping, got %r"
                      % type(value))


# ---------------------------------------------------------------------------
# Symbol registry normalization
# ---------------------------------------------------------------------------
def _symbol_spec(value: Any, kind: str) -> SymbolSpec:
    if isinstance(value, SymbolSpec):
        return value
    if isinstance(value, Mapping):
        data = dict(value)
        data.setdefault("kind", kind)
        return SymbolSpec.from_dict(data)
    # duck-typed object exposing pins/body/bbox
    if hasattr(value, "pins") and hasattr(value, "body"):
        return SymbolSpec.from_dict({
            "kind": getattr(value, "kind", kind),
            "class": getattr(value, "klass", "passive"),
            "pins": list(getattr(value, "pins")),
            "body": list(getattr(value, "body")),
            "bbox": list(getattr(value, "bbox", [-0.5, -0.5, 0.5, 0.5])),
            "texts": list(getattr(value, "texts", [])),
            "native": dict(getattr(value, "native", {}) or {}),
        })
    raise VerifyError("symbol %r value must be SymbolSpec or mapping, got %r"
                      % (kind, type(value)))


def as_symbols(value: Any) -> dict[str, SymbolSpec]:
    """Normalize dict / list / None symbol registries into ``kind -> SymbolSpec``."""
    if value is None:
        return {}
    out: dict[str, SymbolSpec] = {}
    if isinstance(value, Mapping):
        items = value.items()
    elif isinstance(value, (list, tuple)):
        items = []
        for item in value:
            if isinstance(item, SymbolSpec):
                items.append((item.kind, item))
            elif isinstance(item, Mapping) and item.get("kind"):
                items.append((str(item["kind"]), item))
            else:
                raise VerifyError("bad symbol entry %r" % (item,))
    else:
        raise VerifyError("symbols must be a mapping/list/SymbolSpec registry, got %r"
                          % type(value))
    for kind, item in items:
        out[str(kind)] = _symbol_spec(item, str(kind))
    return out


# ---------------------------------------------------------------------------
# Pose transforms (mirror x-axis, then CCW rotation, then translation)
# ---------------------------------------------------------------------------
def pose_dict(pose: Any) -> dict[str, float]:
    if pose is None:
        return {"x": 0.0, "y": 0.0, "rot": 0, "mirror": 0}
    if isinstance(pose, Mapping):
        return {"x": float(pose.get("x", 0.0)), "y": float(pose.get("y", 0.0)),
                "rot": int(pose.get("rot", 0)), "mirror": int(pose.get("mirror", 0))}
    return {"x": float(getattr(pose, "x", 0.0)),
            "y": float(getattr(pose, "y", 0.0)),
            "rot": int(getattr(pose, "rot", 0)),
            "mirror": int(getattr(pose, "mirror", 0))}


def transform_point(point: Point, pose: Mapping[str, Any] | Any) -> Point:
    data = pose_dict(pose)
    rot = data["rot"] % 360
    if rot not in FOUR_ANGLES:
        raise VerifyError("unsupported rotation %r" % (data["rot"],))
    x, y = float(point.x), float(point.y)
    if data["mirror"]:
        y = -y
    if rot == 90:
        x, y = -y, x
    elif rot == 180:
        x, y = -x, -y
    elif rot == 270:
        x, y = y, -x
    return Point(data["x"] + x, data["y"] + y)


def transform_rect(rect: Rect, pose: Mapping[str, Any] | Any) -> Rect:
    corners = [transform_point(Point(rect.x0, rect.y0), pose),
               transform_point(Point(rect.x1, rect.y0), pose),
               transform_point(Point(rect.x1, rect.y1), pose),
               transform_point(Point(rect.x0, rect.y1), pose)]
    return Rect(min(p.x for p in corners), min(p.y for p in corners),
                max(p.x for p in corners), max(p.y for p in corners))


# ---------------------------------------------------------------------------
# Symbol geometry resolution
# ---------------------------------------------------------------------------
def _prim_points(prim: Mapping[str, Any]) -> list[Point]:
    op = prim.get("op")
    if op in ("line", "polyline", "polygon"):
        return [Point(float(p[0]), float(p[1])) for p in prim.get("pts") or []]
    if op == "rect":
        x0, y0, x1, y1 = [float(v) for v in prim.get("rect", [0, 0, 0, 0])]
        return [Point(x0, y0), Point(x1, y1)]
    if op in ("circle", "arc"):
        cx, cy = [float(v) for v in prim.get("c", [0, 0])]
        r = float(prim.get("r", 0.0))
        return [Point(cx - r, cy - r), Point(cx + r, cy + r)]
    if op == "text":
        at = prim.get("at", [0, 0])
        return [Point(float(at[0]), float(at[1]))]
    return []


def symbol_body_rect(spec: SymbolSpec) -> Rect | None:
    """Bounding rect of the body ink (pins excluded); None when body-less."""
    points: list[Point] = []
    for prim in spec.body:
        points.extend(_prim_points(prim))
    if not points:
        return None
    return Rect(min(p.x for p in points), min(p.y for p in points),
                max(p.x for p in points), max(p.y for p in points))


@dataclass
class ComponentGeom:
    """Absolute geometry of one placed component."""

    ref: str
    kind: str
    pose: dict[str, float]
    body_rect: Rect | None
    bbox_rect: Rect
    pins: dict[str, Point] = field(default_factory=dict)
    pin_etypes: dict[str, str] = field(default_factory=dict)
    pin_dirs: dict[str, str] = field(default_factory=dict)


def component_geometry_sheet(sheet: ir.Sheet, symbols: Mapping[str, SymbolSpec],
                             poses: Mapping[str, Any] | None = None
                             ) -> dict[str, ComponentGeom]:
    """``ref -> ComponentGeom`` for one sheet, with optional Placement poses."""
    out: dict[str, ComponentGeom] = {}
    for comp in sheet.components:
        spec = symbols.get(comp.kind)
        if spec is not None and getattr(spec, "dynamic_pins", None):
            from ..symbols.dynamic import expand_dynamic
            spec = expand_dynamic(spec, dict(comp.params or {}))
        pose = pose_dict(poses.get(comp.ref, comp.pose) if poses else comp.pose)
        if spec is None:
            # No symbol: keep the declared pose as a point bbox; DRC body
            # checks are skipped for this component (reported by ERC).
            out[comp.ref] = ComponentGeom(
                ref=comp.ref, kind=comp.kind, pose=pose, body_rect=None,
                bbox_rect=Rect(pose["x"] - 0.5, pose["y"] - 0.5,
                               pose["x"] + 0.5, pose["y"] + 0.5))
            continue
        body = symbol_body_rect(spec)
        body_abs = transform_rect(body, pose) if body is not None else None
        bbox_abs = transform_rect(spec.bbox_rect, pose)
        pins: dict[str, Point] = {}
        etypes: dict[str, str] = {}
        dirs: dict[str, str] = {}
        for pin in spec.pins:
            name = str(pin.get("name"))
            at = pin.get("at") or [0.0, 0.0]
            pins[name] = transform_point(Point(float(at[0]), float(at[1])), pose)
            etypes[name] = str(pin.get("etype") or "passive")
            dirs[name] = str(pin.get("dir") or "")
        out[comp.ref] = ComponentGeom(
            ref=comp.ref, kind=comp.kind, pose=pose, body_rect=body_abs,
            bbox_rect=bbox_abs, pins=pins, pin_etypes=etypes, pin_dirs=dirs)
    return out


def component_geometry(design: ir.Design, symbols: Mapping[str, SymbolSpec]
                       ) -> dict[str, ComponentGeom]:
    """``ref -> ComponentGeom`` for the first sheet (single-sheet convenience)."""
    sheet = design.sheets[0] if design.sheets else ir.Sheet()
    return component_geometry_sheet(sheet, symbols)


def component_pin_meta(symbols: Mapping[str, SymbolSpec], kind: str
                       ) -> dict[str, dict[str, Any]]:
    """``pin_name -> pin dict`` for a symbol kind (empty when unknown)."""
    spec = symbols.get(kind)
    if spec is None:
        return {}
    return {str(p.get("name")): p for p in spec.pins}


# ---------------------------------------------------------------------------
# RoutedIR / LabeledIR normalization
# ---------------------------------------------------------------------------
def _as_mapping(value: Any, what: str) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, Mapping):
        return dict(value)
    if hasattr(value, "as_dict"):
        data = value.as_dict()
        if isinstance(data, Mapping):
            return dict(data)
    raise VerifyError("%s must be a mapping or expose as_dict(), got %r"
                      % (what, type(value)))


def routed_dict(value: Any) -> dict[str, Any]:
    return _as_mapping(value, "routed IR")


def labeled_dict(value: Any) -> dict[str, Any]:
    return _as_mapping(value, "labeled IR")


def placement_dict(value: Any) -> dict[str, Any]:
    return _as_mapping(value, "placement")


def sheet_size(placement: Mapping[str, Any], sheet_id: str = "main"
               ) -> tuple[float, float] | None:
    sizes = placement.get("sheet_sizes") or {}
    item = sizes.get(sheet_id) or sizes.get("main")
    if not item:
        return None
    try:
        w = float(item.get("w") if isinstance(item, Mapping) else item[0])
        h = float(item.get("h") if isinstance(item, Mapping) else item[1])
    except (TypeError, ValueError, IndexError, KeyError):
        return None
    return (w, h) if w > 0 and h > 0 else None


# ---------------------------------------------------------------------------
# Violations
# ---------------------------------------------------------------------------
def violation(rule: str, severity: str, message: str, *, sheet: str | None = None,
              refs: Iterable[str] | None = None, nets: Iterable[str] | None = None,
              location: Sequence[float] | None = None,
              data: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Build one machine-readable finding (same shape for ERC and DRC)."""
    if severity not in ("error", "warning"):
        raise VerifyError("severity must be error/warning, got %r" % (severity,))
    item: dict[str, Any] = {"rule": str(rule), "severity": severity,
                            "message": str(message)}
    if sheet is not None:
        item["sheet"] = str(sheet)
    if refs:
        item["refs"] = [str(r) for r in refs]
    if nets:
        item["nets"] = [str(n) for n in nets]
    if location is not None:
        item["location"] = [round(float(location[0]), 4),
                            round(float(location[1]), 4)]
    if data:
        item["data"] = dict(data)
    return item


def split_findings(findings: Iterable[dict[str, Any]]) -> tuple[list[dict], list[dict]]:
    errors, warnings = [], []
    for item in findings:
        (errors if item.get("severity") == "error" else warnings).append(item)
    return errors, warnings


def finding_sort_key(item: Mapping[str, Any]) -> tuple:
    return (str(item.get("rule")), str(item.get("sheet") or ""),
            ",".join(item.get("nets") or []), ",".join(item.get("refs") or []),
            str(item.get("message")))


__all__ = ["VerifyError", "design_from_dict", "as_design", "as_symbols",
           "pose_dict", "transform_point", "transform_rect", "symbol_body_rect",
           "ComponentGeom", "component_geometry", "component_geometry_sheet",
           "component_pin_meta", "routed_dict", "labeled_dict", "placement_dict",
           "sheet_size", "violation", "split_findings", "finding_sort_key"]
