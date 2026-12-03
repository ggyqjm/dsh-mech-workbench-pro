#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Schematic Compiler v2 — DesignIR 数据模型（唯一图结构契约）。

本模块只依赖标准库与 schc.geometry；不得 import 其它 schc 子模块。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .geometry import Point

NET_CLASSES = {"power", "ground", "analog", "digital", "clock",
               "differential", "bus", "nc"}
DIRECTIONS = {"in", "out", "bidir", "passive", "power"}


@dataclass(frozen=True)
class Pose:
    x: float = 0.0
    y: float = 0.0
    rot: int = 0
    mirror: int = 0

    def __post_init__(self) -> None:
        if self.rot not in (0, 90, 180, 270):
            raise ValueError("Pose.rot must be 0/90/180/270, got %r" % (self.rot,))
        if self.mirror not in (0, 1):
            raise ValueError("Pose.mirror must be 0 or 1")

    def as_dict(self) -> dict[str, Any]:
        return {"x": self.x, "y": self.y, "rot": self.rot, "mirror": self.mirror}


@dataclass(frozen=True)
class PinRef:
    component: str
    pin: str

    def __str__(self) -> str:
        return "%s.%s" % (self.component, self.pin)

    @classmethod
    def parse(cls, text: str) -> "PinRef":
        if "." not in text:
            raise ValueError("PinRef must look like 'R1.1', got %r" % (text,))
        comp, pin = text.rsplit(".", 1)
        if not comp or not pin:
            raise ValueError("PinRef must look like 'R1.1', got %r" % (text,))
        return cls(comp, pin)


@dataclass
class Component:
    ref: str
    kind: str
    pose: Pose = field(default_factory=Pose)
    params: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"ref": self.ref, "kind": self.kind, "pose": self.pose.as_dict(),
                "params": dict(self.params)}


@dataclass
class Net:
    name: str
    pins: list[PinRef] = field(default_factory=list)
    klass: str = "analog"
    constraints: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.klass not in NET_CLASSES:
            raise ValueError("Net.klass %r not in %s" % (self.klass, sorted(NET_CLASSES)))

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "class": self.klass,
                "pins": [str(p) for p in self.pins],
                "constraints": dict(self.constraints)}


@dataclass
class Port:
    name: str
    net: str
    direction: str = "passive"

    def __post_init__(self) -> None:
        if self.direction not in DIRECTIONS:
            raise ValueError("Port.direction %r not in %s" % (self.direction, sorted(DIRECTIONS)))

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "direction": self.direction, "net": self.net}


@dataclass
class Sheet:
    id: str = "main"
    components: list[Component] = field(default_factory=list)
    nets: list[Net] = field(default_factory=list)
    ports: list[Port] = field(default_factory=list)
    constraints: list[dict[str, Any]] = field(default_factory=list)

    def component(self, ref: str) -> Component:
        for c in self.components:
            if c.ref == ref:
                return c
        raise KeyError("component %r not found" % (ref,))

    def net(self, name: str) -> Net:
        for n in self.nets:
            if n.name == name:
                return n
        raise KeyError("net %r not found" % (name,))

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id,
                "components": [c.as_dict() for c in self.components],
                "nets": [n.as_dict() for n in self.nets],
                "ports": [p.as_dict() for p in self.ports],
                "constraints": list(self.constraints)}


@dataclass
class Design:
    sheets: list[Sheet] = field(default_factory=lambda: [Sheet()])
    styles: dict[str, Any] = field(default_factory=dict)
    version: int = 2

    def sheet(self, sheet_id: str | None = None) -> Sheet:
        if sheet_id is None:
            return self.sheets[0]
        for s in self.sheets:
            if s.id == sheet_id:
                return s
        raise KeyError("sheet %r not found" % (sheet_id,))

    def as_dict(self) -> dict[str, Any]:
        return {"version": self.version,
                "sheets": [s.as_dict() for s in self.sheets],
                "styles": dict(self.styles)}


def validate_design(design: Design, symbol_kinds: Iterable[str] | None = None) -> list[str]:
    """Return a list of human-readable violations; empty means valid."""
    errors: list[str] = []
    known = set(symbol_kinds) if symbol_kinds is not None else None
    for sheet in design.sheets:
        refs: set[str] = set()
        pin_owner: dict[str, str] = {}
        for c in sheet.components:
            if c.ref in refs:
                errors.append("sheet %s: duplicate component ref %s" % (sheet.id, c.ref))
            refs.add(c.ref)
            if known is not None and c.kind not in known:
                errors.append("sheet %s: unknown symbol kind %s (%s)"
                              % (sheet.id, c.kind, c.ref))
        for net in sheet.nets:
            for pin in net.pins:
                key = str(pin)
                if key in pin_owner and net.klass != "nc":
                    errors.append("sheet %s: pin %s on two nets (%s, %s)"
                                  % (sheet.id, key, pin_owner[key], net.name))
                pin_owner[key] = net.name
                if pin.component not in refs:
                    errors.append("sheet %s: net %s references missing component %s"
                                  % (sheet.id, net.name, pin.component))
        for port in sheet.ports:
            if not any(n.name == port.net for n in sheet.nets):
                errors.append("sheet %s: port %s references missing net %s"
                              % (sheet.id, port.name, port.net))
    return errors


def iter_pins(design: Design) -> Iterable[tuple[str, PinRef]]:
    for sheet in design.sheets:
        for net in sheet.nets:
            for pin in net.pins:
                yield sheet.id, pin


__all__ = ["NET_CLASSES", "DIRECTIONS", "Pose", "PinRef", "Component", "Net",
           "Port", "Sheet", "Design", "validate_design", "iter_pins"]
