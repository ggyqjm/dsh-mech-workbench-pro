#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Netlist-level electrical contract checks (ELEC-*).

ERC answers "are pins/nets structurally legal"; this module answers the next
question: "does the netlist make electrical sense before a single wire is
drawn?".  It runs on DesignIR, independent of placement/routing, so a bad
netlist can never be hidden by a high exam/readability score.

Rules
-----
ELEC-001  ideal voltage source short-circuited (positive and negative on one net)
ELEC-002  inconsistent ideal voltage-source loop (KVL violation / source clash)
ELEC-003  op-amp non-inverting and inverting inputs shorted together
ELEC-004  required symbol pin missing from the netlist / pin count mismatch
ELEC-005  net references a pin that does not exist on the symbol
ELEC-006  two-terminal component shorted by its own pins (R/C/L/D/SW/FUSE/LAMP)
ELEC-007  transistor control terminal (B/G) floating on a one-pin, non-port net
ELEC-008  multi-terminal device has all pins collapsed onto one net
ELEC-009  ideal current source short-circuited (zero-voltage, no current transfer)
ELEC-010  ideal voltage source with zero/unknown conflict on same rail pair
ELEC-011  passive/device value malformed or non-positive (when given)
ELEC-012  power rail shorted to ground through an ideal voltage source of 0 V

The checks are deliberately conservative: only provable electrical defects are
errors; unusual but legal textbook topologies (negative supplies, floating
transformer secondaries, open coupling-cap ports) are left untouched.
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from typing import Any, Iterable, Mapping

from .. import ir
from . import model

RULES = ("ELEC-001", "ELEC-002", "ELEC-003", "ELEC-004", "ELEC-005",
         "ELEC-006", "ELEC-007", "ELEC-008", "ELEC-009", "ELEC-010",
         "ELEC-011", "ELEC-012")

_TWO_PIN_PASSIVES = {
    "R", "R_pot", "R_var", "R_nTC", "R_PTC", "C", "C_pol", "C_var", "L",
    "L_core", "L_var", "D", "D_zener", "D_led", "D_schottky", "D_tvs",
    "D_var", "D_photo", "SW", "SW_push", "FUSE", "LAMP", "XTAL",
}
_DIODE_LIKE = {"D", "D_zener", "D_led", "D_schottky", "D_tvs", "D_var", "D_photo"}
_DYNAMIC = {
    "IC", "Block", "Header", "R_array", "Bus", "Port", "Rail", "TP", "Probe",
    "NC", "Sum", "RTL", "PLD", "ROM", "SRAM", "FLASH",
}

# SI suffix table; note that 'm' is milli and 'M' is mega (case-sensitive).
_SUFFIX = {
    "p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6,
    "m": 1e-3, "": 1.0, "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9, "T": 1e12,
}
_NUM_RE = re.compile(
    r"^\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*"
    r"(p|n|u|µ|μ|m|k|K|M|G|T)?\s*(?:Ω|ohm|Ohm|OHM|F|H|V|A|Hz|s)?\s*$")


def parse_value(raw: Any) -> float | None:
    """Parse engineering values like ``4.7k`` / ``10mV`` / ``100nF``.

    Returns None for non-numeric labels (part numbers, ``!`` etc.).
    """
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
        return value if math.isfinite(value) else None
    text = str(raw).strip()
    if not text:
        return None
    m = _NUM_RE.match(text)
    if not m:
        return None
    try:
        value = float(m.group(1)) * _SUFFIX[m.group(2) or ""]
    except (KeyError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _kind_of(sheet: ir.Sheet, ref: str) -> str | None:
    for comp in sheet.components:
        if comp.ref == ref:
            return comp.kind
    return None


def _component_map(sheet: ir.Sheet) -> dict[ir.PinRef, ir.Component]:
    result: dict[ir.PinRef, ir.Component] = {}
    for comp in sheet.components:
        for pin in _symbol_pin_names(comp):
            result[ir.PinRef(comp.ref, pin)] = comp
    return result


def _symbol_pin_names(comp: ir.Component) -> list[str]:
    pins = (comp.params or {}).get("_pins")
    if isinstance(pins, (list, tuple)) and pins:
        return [str(p) for p in pins]
    return []


def _value_of(comp: ir.Component) -> Any:
    params = comp.params or {}
    return params.get("value", params.get("val", params.get("param")))


def _symbols_map(symbols: Any) -> dict[str, Any]:
    return model.as_symbols(symbols)


def _pin_set(spec: Any) -> tuple[set[str], set[str]]:
    """Return (required_pin_names, all_pin_names) for a fixed SymbolSpec."""
    required: set[str] = set()
    all_names: set[str] = set()
    if spec is None or not hasattr(spec, "pins"):
        return required, all_names
    for pin in spec.pins:
        if isinstance(pin, Mapping):
            name = str(pin.get("name"))
            glyph = bool(pin.get("glyph_only"))
            etype = str(pin.get("etype") or "passive")
        else:
            name = str(getattr(pin, "name", ""))
            glyph = bool(getattr(pin, "glyph_only", False))
            etype = str(getattr(pin, "etype", "passive"))
        if not name:
            continue
        all_names.add(name)
        if glyph or etype == "no_connect":
            continue
        required.add(name)
    return required, all_names


def _parse_voltage(comp: ir.Component) -> float | None:
    return parse_value(_value_of(comp))


def _check_voltage_loops(sheet: ir.Sheet, pin_net: Mapping[ir.PinRef, str],
                         comps: Mapping[str, ir.Component],
                         findings: list[dict[str, Any]]) -> None:
    """Weighted union-find for ideal DC voltage sources: V(p)-V(n)=value."""
    parent: dict[str, str] = {}
    offset: dict[str, float] = {}  # potential(node) - potential(parent)

    def find(x: str) -> tuple[str, float]:
        if x not in parent:
            parent[x] = x
            offset[x] = 0.0
            return x, 0.0
        if parent[x] == x:
            return x, 0.0
        root, d = find(parent[x])
        offset[x] += d
        parent[x] = root
        return root, offset[x]

    def union(a: str, b: str, diff: float) -> tuple[bool, float]:
        # constraint: V(a) - V(b) = diff
        ra, da = find(a)
        rb, db = find(b)
        if ra == rb:
            return abs((da - db) - diff) <= 1e-9, (da - db)
        parent[ra] = rb
        offset[ra] = db + diff - da
        return True, 0.0

    for comp in sheet.components:
        kind = comp.kind
        if kind not in ("V", "VAC", "VDC"):
            continue
        pins = [f"{comp.ref}.1", f"{comp.ref}.2"]
        pn = [pin_net.get(ir.PinRef(comp.ref, "1")),
              pin_net.get(ir.PinRef(comp.ref, "2"))]
        if pn[0] is None or pn[1] is None:
            continue
        if pn[0] == pn[1]:
            findings.append(model.violation(
                "ELEC-001", "error",
                "电压源 %s 正负端短接在同一网络 %r" % (comp.ref, pn[0]),
                sheet=sheet.id, refs=[comp.ref], nets=[pn[0]]))
            continue
        value = _parse_voltage(comp)
        if value is None:
            if kind == "VAC":
                # AC source phase/amplitude cannot participate in a DC KVL loop.
                continue
            findings.append(model.violation(
                "ELEC-010", "warning",
                "电压源 %s 的数值无法解析（%r），跳过直流回路一致性检查"
                % (comp.ref, _value_of(comp)),
                sheet=sheet.id, refs=[comp.ref], nets=sorted(set(pn))))
            continue
        if abs(value) < 1e-15 and kind == "V":
            # A 0 V source is an ammeter/short model.  It is legal for current
            # measurement, but a rail-to-ground 0 V source is flagged below.
            pass
        ok, got = union(str(pn[0]), str(pn[1]), value)
        if not ok:
            findings.append(model.violation(
                "ELEC-002", "error",
                "理想电压源 %s 与已有一条电压源路径冲突：要求 V(%s)-V(%s)=%g V，"
                "现有路径为 %g V（KVL 不成立）"
                % (comp.ref, pn[0], pn[1], value, got),
                sheet=sheet.id, refs=[comp.ref], nets=sorted(set(pn))))

    # explicit rail-to-ground zero-volt source
    for comp in sheet.components:
        if comp.kind not in ("V", "VDC"):
            continue
        value = _parse_voltage(comp)
        if value is None or abs(value) > 1e-15:
            continue
        a = pin_net.get(ir.PinRef(comp.ref, "1"))
        b = pin_net.get(ir.PinRef(comp.ref, "2"))
        if not a or not b or a == b:
            continue
        klass = {net.name: net.klass for net in sheet.nets}
        if klass.get(a) in ("ground", "power") and klass.get(b) in ("ground", "power") \
                and klass.get(a) != klass.get(b):
            findings.append(model.violation(
                "ELEC-012", "error",
                "0 V 电压源 %s 把电源网络 %r 与地网络 %r 理想短接"
                % (comp.ref, a, b),
                sheet=sheet.id, refs=[comp.ref], nets=[a, b]))


def _check_sheet(sheet: ir.Sheet, symbols: Mapping[str, Any],
                 findings: list[dict[str, Any]]) -> dict[str, int]:
    pin_net: dict[ir.PinRef, str] = {}
    nets_by_pin: dict[ir.PinRef, list[str]] = defaultdict(list)
    net_pins: dict[str, list[ir.PinRef]] = defaultdict(list)
    for net in sheet.nets:
        for pin in net.pins:
            pin_net[pin] = net.name
            nets_by_pin[pin].append(net.name)
            net_pins[net.name].append(pin)

    comps = {comp.ref: comp for comp in sheet.components}
    # duplicate refs first (component map would otherwise hide one)
    seen_ref: dict[str, int] = {}
    for comp in sheet.components:
        seen_ref[comp.ref] = seen_ref.get(comp.ref, 0) + 1
    for ref, count in seen_ref.items():
        if count > 1:
            findings.append(model.violation(
                "ELEC-004", "error",
                "位号 %s 重复 %d 次，多个元件会共用同一组引脚网络" % (ref, count),
                sheet=sheet.id, refs=[ref]))

    pin_to_comp: dict[ir.PinRef, ir.Component] = {}
    for comp in sheet.components:
        for pin in [p for p in pin_net if p.component == comp.ref]:
            pin_to_comp.setdefault(pin, comp)

    # pin existence + required pin coverage
    for comp in sheet.components:
        spec = symbols.get(comp.kind) if symbols else None
        if comp.kind in _DYNAMIC or spec is None:
            continue
        required, all_names = _pin_set(spec)
        used_pins = {p.pin for p in nets_by_pin if p.component == comp.ref}
        for pin_name in used_pins:
            if all_names and pin_name not in all_names:
                findings.append(model.violation(
                    "ELEC-005", "error",
                    "元件 %s（%s）不存在引脚 %r；合法引脚为 %s"
                    % (comp.ref, comp.kind, pin_name, ", ".join(sorted(all_names))),
                    sheet=sheet.id, refs=["%s.%s" % (comp.ref, pin_name)]))
        for pin_name in sorted(required - used_pins):
            # DFF/JKFF complementary output is conventionally optional.
            if pin_name.lower() in ("qn", "q") and comp.kind.upper() in (
                    "DFF", "DFF_NEG", "DFF_EN", "DFF_EN_NEG", "JKFF", "JKFF_NEG"):
                continue
            findings.append(model.violation(
                "ELEC-004", "error",
                "元件 %s（%s）缺少必需引脚 %s，网表不完整"
                % (comp.ref, comp.kind, pin_name),
                sheet=sheet.id, refs=["%s.%s" % (comp.ref, pin_name)]))
        # all pins collapsed for multi-terminal device
        if all_names and len(all_names) >= 3:
            distinct = {pin_net[p] for p in nets_by_pin
                        if p.component == comp.ref and p in pin_net}
            if distinct and len(distinct) == 1:
                findings.append(model.violation(
                    "ELEC-008", "error",
                    "%s 端元件 %s 的全部引脚都接在同一网络 %r 上"
                    % (len(all_names), comp.ref, next(iter(distinct))),
                    sheet=sheet.id, refs=[comp.ref], nets=list(distinct)))

    # pin belongs to multiple non-NC nets
    for pin, names in nets_by_pin.items():
        non_nc = [n for n in names if not any(
            net.name == n and net.klass == "nc" for net in sheet.nets)]
        if len(set(non_nc)) >= 2:
            findings.append(model.violation(
                "ELEC-005", "error",
                "引脚 %s 同时属于多个网络 %s" % (pin, ", ".join(sorted(set(non_nc)))),
                sheet=sheet.id, refs=[str(pin)], nets=sorted(set(non_nc))))

    # two-terminal shorts, collapsed devices, value sanity
    for comp in sheet.components:
        spec = symbols.get(comp.kind) if symbols else None
        _, all_names = _pin_set(spec)
        if spec is None and comp.kind in _TWO_PIN_PASSIVES:
            all_names = {"1", "2"}
        pin_names = sorted(all_names) if all_names else sorted(
            {p.pin for p in nets_by_pin if p.component == comp.ref})
        if len(pin_names) == 2 and comp.kind in _TWO_PIN_PASSIVES:
            a = pin_net.get(ir.PinRef(comp.ref, pin_names[0]))
            b = pin_net.get(ir.PinRef(comp.ref, pin_names[1]))
            if a is not None and a == b:
                findings.append(model.violation(
                    "ELEC-006", "error",
                    "两端元件 %s（%s）被自身引脚短接在网络 %r 上"
                    % (comp.ref, comp.kind, a),
                    sheet=sheet.id, refs=[comp.ref], nets=[a]))
        # value checks for R/C/L
        if comp.kind in ("R", "R_pot", "R_var", "C", "C_pol", "C_var", "L",
                         "L_core", "L_var"):
            raw = _value_of(comp)
            if raw is None:
                continue
            value = parse_value(raw)
            if value is None:
                findings.append(model.violation(
                    "ELEC-011", "warning",
                    "元件 %s 的数值 %r 无法解析为工程数值" % (comp.ref, raw),
                    sheet=sheet.id, refs=[comp.ref]))
            elif value <= 0:
                findings.append(model.violation(
                    "ELEC-011", "error",
                    "元件 %s 的数值 %r 必须大于 0" % (comp.ref, raw),
                    sheet=sheet.id, refs=[comp.ref]))

    # op-amp input short
    for comp in sheet.components:
        if comp.kind not in ("U",):
            continue
        a = pin_net.get(ir.PinRef(comp.ref, "in1"))
        b = pin_net.get(ir.PinRef(comp.ref, "in2"))
        if a is not None and a == b:
            findings.append(model.violation(
                "ELEC-003", "error",
                "运放 %s 的反相与同相输入端短接在网络 %r，差分输入恒为 0"
                % (comp.ref, a),
                sheet=sheet.id, refs=[comp.ref], nets=[a]))

    # current source short
    for comp in sheet.components:
        if comp.kind not in ("I", "IAC", "IDC"):
            continue
        a = pin_net.get(ir.PinRef(comp.ref, "1"))
        b = pin_net.get(ir.PinRef(comp.ref, "2"))
        if a is not None and a == b:
            findings.append(model.violation(
                "ELEC-009", "error",
                "理想电流源 %s 两端被短接在同一网络 %r，无法向外部网络输出电流"
                % (comp.ref, a),
                sheet=sheet.id, refs=[comp.ref], nets=[a]))

    # transistor control terminal floating (one-pin non-port net)
    port_nets = {str(p.net) for p in sheet.ports}
    for comp in sheet.components:
        control = None
        if comp.kind.startswith("Q_") or comp.kind in ("IGBT",):
            control = "B" if comp.kind.startswith("Q_") else "G"
        elif comp.kind.startswith("M_") or comp.kind.startswith("J_"):
            control = "G"
        if not control:
            continue
        net_name = pin_net.get(ir.PinRef(comp.ref, control))
        if net_name is None:
            continue
        net_pins_list = net_pins.get(net_name, [])
        if len(net_pins_list) == 1 and net_name not in port_nets:
            findings.append(model.violation(
                "ELEC-007", "error",
                "晶体管 %s 的控制端 %s 接在网络 %r 上，但该网络无任何其他连接或端口"
                % (comp.ref, control, net_name),
                sheet=sheet.id, refs=["%s.%s" % (comp.ref, control)], nets=[net_name]))

    _check_voltage_loops(sheet, pin_net, comps, findings)

    return {"components": len(sheet.components), "nets": len(sheet.nets),
            "pins": len(pin_net)}


def run(design: ir.Design | Mapping[str, Any], symbols: Any = None) -> dict[str, Any]:
    """Run ELEC-* checks on every sheet of *design*."""
    d = model.as_design(design)
    reg = _symbols_map(symbols)
    findings: list[dict[str, Any]] = []
    stats = {"sheets": len(d.sheets), "components": 0, "nets": 0,
             "pins": 0, "symbols": len(reg)}
    for sheet in d.sheets:
        stats.update({k: stats[k] + v for k, v in _check_sheet(sheet, reg, findings).items()
                      if k in ("components", "nets", "pins")})
    findings.sort(key=model.finding_sort_key)
    errors, warnings = model.split_findings(findings)
    return {"errors": errors, "warnings": warnings,
            "checked": stats, "rules": list(RULES),
            "status": "pass" if not errors else "fail"}


__all__ = ["RULES", "run", "parse_value"]