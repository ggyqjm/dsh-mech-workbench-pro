#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Electrical rule check (ERC) for schematic v2 DesignIR.

The rule engine is table driven over the electrical types carried by the
``SymbolSpec`` registry (contract §2).  It deliberately only implements rules
that can be decided from connectivity + etype metadata; value/polarity checks
belong to the subject solver / human review (see docs/schematic-erc.md §3.1).

Findings use the shared shape from :mod:`schc.verify.model`:

    {"rule": "ERC-010", "severity": "error", "message": "...",
     "sheet": "main", "refs": [...], "nets": [...]}

Rule ids are stable; the legacy v1 rule ids are noted per rule in comments.
"""
from __future__ import annotations

from typing import Any, Mapping

from .. import ir
from ..symbols.spec import SymbolSpec
from . import model

# Pin electrical types of the frozen SymbolSpec contract.
ETYPE_VALUES = ("input", "output", "bidirectional", "power_in", "passive",
                "no_connect")
DRIVER_ETYPES = ("output", "power_in", "passive", "bidirectional")
BUS_DRIVER_KINDS = ("TRI", "OC", "OD", "TG")
BLOCK_KINDS = ("Block", "Sum", "IC")
TRI_KINDS = ("TRI", "TG")
# Dynamic-pin symbols: the netlist may declare arbitrary pin names through
# ``params`` (e.g. the 555 timer's trg/thr/dis/rst/cv).  Their etype is inferred
# from the pin name with the same prefix rule as the v1 registry; the fixed
# pins in the SymbolSpec are defaults only.
DYNAMIC_PIN_KINDS = ("Block", "IC", "Sum", "HEADER", "R_array", "MIXER_RING")

RULES = (
    "ERC-001",  # duplicate component ref (validate_design)
    "ERC-002",  # symbol kind not in registry
    "ERC-003",  # net references a missing component
    "ERC-004",  # pin name not on the symbol
    "ERC-005",  # duplicate net name
    "ERC-006",  # pin belongs to two non-NC nets
    "ERC-007",  # empty net
    "ERC-008",  # single-pin floating net
    "ERC-009",  # component pin not connected to any net
    "ERC-010",  # two outputs shorted (legacy R1 / doc ERC-01)
    "ERC-011",  # input without driver (legacy R2 / doc ERC-02)
    "ERC-012",  # power conflict (legacy R3)
    "ERC-013",  # power net undriven (legacy ERC-03 / doc ERC-03)
    "ERC-014",  # no_connect pin wired (legacy R4 / doc ERC-04)
    "ERC-015",  # passive pin floating (legacy R6 / doc ERC-06)
    "ERC-016",  # tri-state output tied to a power rail (legacy R5 / doc ERC-05)
    "ERC-017",  # port references a missing net
    "ERC-018",  # duplicate port name
)


def _pin_label(component: ir.Component | None, pin: str) -> str:
    if component is None:
        return pin
    return "%s.%s" % (component.ref, pin) if pin else component.ref


def _kind_of(sheet: ir.Sheet, ref: str) -> str | None:
    for comp in sheet.components:
        if comp.ref == ref:
            return comp.kind
    return None


def _pin_etype(sheet: ir.Sheet, pin: ir.PinRef,
               symbols: Mapping[str, SymbolSpec]) -> str:
    comp = next((c for c in sheet.components if c.ref == pin.component), None)
    if comp is None:
        return "passive"
    spec = symbols.get(comp.kind)
    if spec is None:
        return "passive"
    for item in spec.pins:
        if str(item.get("name")) == pin.pin:
            return str(item.get("etype") or "passive")
    if comp.kind in DYNAMIC_PIN_KINDS:
        return _dynamic_etype(pin.pin)
    return "passive"


def _dynamic_etype(name: str) -> str:
    """Infer etype for dynamic Block/IC pins (v1 registry-compatible rule)."""
    key = str(name).strip().lower()
    if key in ("out", "y", "q", "qn", "cout", "s", "dout") or \
            key.startswith(("out", "y", "q", "dout")):
        return "output"
    if key in ("vcc", "vdd", "vee", "vss", "gnd", "vref", "power"):
        return "power_in"
    if key in ("clk", "clr", "en", "we", "rst", "en_port"):
        return "input"
    if key == "nc":
        return "no_connect"
    if key.startswith(("d", "in", "a", "s", "j", "k", "t", "r", "addr",
                       "ser", "din")):
        return "input"
    return "passive"


def _declared_port_nets(sheet: ir.Sheet) -> set[str]:
    return {port.net for port in sheet.ports}


def _check_component_names(sheet: ir.Sheet, findings: list[dict[str, Any]]) -> None:
    seen: dict[str, int] = {}
    for comp in sheet.components:
        seen[comp.ref] = seen.get(comp.ref, 0) + 1
    for ref, count in seen.items():
        if count > 1:
            findings.append(model.violation(
                "ERC-001", "error",
                "sheet %s: component ref %s declared %d times" % (sheet.id, ref, count),
                sheet=sheet.id, refs=[ref]))


def _check_symbols(sheet: ir.Sheet, symbols: Mapping[str, SymbolSpec],
                   findings: list[dict[str, Any]]) -> None:
    if not symbols:
        return
    for comp in sheet.components:
        if comp.kind not in symbols:
            findings.append(model.violation(
                "ERC-002", "error",
                "sheet %s: %s uses unknown symbol kind %r (not in registry)"
                % (sheet.id, comp.ref, comp.kind),
                sheet=sheet.id, refs=[comp.ref], data={"kind": comp.kind}))


def _check_net_names(sheet: ir.Sheet, findings: list[dict[str, Any]]) -> None:
    seen: dict[str, int] = {}
    for net in sheet.nets:
        seen[net.name] = seen.get(net.name, 0) + 1
    for name, count in seen.items():
        if count > 1:
            findings.append(model.violation(
                "ERC-005", "error",
                "sheet %s: net name %r declared %d times" % (sheet.id, name, count),
                sheet=sheet.id, nets=[name]))


def _check_pin_membership(sheet: ir.Sheet,
                          symbols: Mapping[str, SymbolSpec],
                          findings: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Return pin -> [net names]; emit ERC-003/004/006."""
    occurrences: dict[str, list[str]] = {}
    refs = {comp.ref for comp in sheet.components}
    for net in sheet.nets:
        for pin in net.pins:
            key = str(pin)
            occurrences.setdefault(key, []).append(net.name)
            if pin.component not in refs:
                findings.append(model.violation(
                    "ERC-003", "error",
                    "sheet %s: net %r references missing component %r (%s)"
                    % (sheet.id, net.name, pin.component, key),
                    sheet=sheet.id, refs=[key], nets=[net.name]))
                continue
            spec = symbols.get(_kind_of(sheet, pin.component) or "")
            if symbols and spec is not None:
                names = {str(p.get("name")) for p in spec.pins}
                if pin.pin not in names and spec.kind not in DYNAMIC_PIN_KINDS:
                    findings.append(model.violation(
                        "ERC-004", "error",
                        "sheet %s: symbol %r has no pin %r (%s)"
                        % (sheet.id, spec.kind, pin.pin, key),
                        sheet=sheet.id, refs=[key], nets=[net.name]))
    for key, nets in occurrences.items():
        if len(nets) < 2:
            continue
        non_nc = [n for n in nets if n not in _nc_net_names(sheet)]
        if len(non_nc) >= 2:
            findings.append(model.violation(
                "ERC-006", "error",
                "sheet %s: pin %s belongs to %d nets (%s); a pin may join at most "
                "one net (NC excepted)" % (sheet.id, key, len(non_nc),
                                           ", ".join(non_nc)),
                sheet=sheet.id, refs=[key], nets=non_nc))
    return occurrences


def _nc_net_names(sheet: ir.Sheet) -> set[str]:
    return {net.name for net in sheet.nets if net.klass == "nc"}


def _check_unconnected_pins(sheet: ir.Sheet, symbols: Mapping[str, SymbolSpec],
                            occurrences: Mapping[str, list[str]],
                            findings: list[dict[str, Any]]) -> None:
    if not symbols:
        return
    for comp in sheet.components:
        spec = symbols.get(comp.kind)
        if spec is None or comp.kind in DYNAMIC_PIN_KINDS:
            continue
        for pin in spec.pins:
            name = str(pin.get("name"))
            if pin.get("glyph_only"):
                continue
            if str(pin.get("etype") or "passive") == "no_connect":
                continue
            if (name == "qn" and str(comp.kind).upper() in
                    ("DFF", "DFF_EN", "JKFF")
                    and "%s.q" % comp.ref in occurrences):
                # 时序件未使用的互补输出 qn 允许悬空（教材图常规画法）
                continue
            if "%s.%s" % (comp.ref, name) not in occurrences:
                findings.append(model.violation(
                    "ERC-009", "warning",
                    "sheet %s: pin %s.%s is not connected to any net"
                    % (sheet.id, comp.ref, name),
                    sheet=sheet.id, refs=["%s.%s" % (comp.ref, name)]))


def _check_nets(sheet: ir.Sheet, symbols: Mapping[str, SymbolSpec],
                findings: list[dict[str, Any]], open_ports: bool = False) -> None:
    port_nets = _declared_port_nets(sheet)
    nc_names = _nc_net_names(sheet)
    for net in sheet.nets:
        pins = list(net.pins)
        etypes = [_pin_etype(sheet, pin, symbols) for pin in pins]
        kinds = [_kind_of(sheet, pin.component) for pin in pins]
        name = net.name
        if not pins:
            findings.append(model.violation(
                "ERC-007", "warning",
                "sheet %s: net %r has no pins" % (sheet.id, name),
                sheet=sheet.id, nets=[name]))
            continue
        if len(pins) == 1:
            alone = pins[0]
            etype = etypes[0]
            # open_ports=True declares that bare terminals are intentional
            # (v1 ERC R6 exemption: the open end of a coupling capacitor is
            # not a dangling pad).
            if name not in port_nets and net.klass != "nc" and etype != "no_connect" \
                    and not (open_ports and etype == "passive"):
                rule = "ERC-015" if etype == "passive" else "ERC-008"
                findings.append(model.violation(
                    rule, "warning",
                    "sheet %s: pin %s sits alone on net %r (floating %s pin)"
                    % (sheet.id, str(alone), name, etype),
                    sheet=sheet.id, refs=[str(alone)], nets=[name]))
        # ERC-010: two outputs shorted (legacy R1)
        outputs = [pin for pin, etype in zip(pins, etypes) if etype == "output"]
        if len(outputs) >= 2:
            exempt = all(kind in BUS_DRIVER_KINDS + BLOCK_KINDS for kind in kinds)
            if not exempt:
                findings.append(model.violation(
                    "ERC-010", "error",
                    "sheet %s: net %r shorts %d outputs (%s)"
                    % (sheet.id, name, len(outputs),
                       ", ".join(str(p) for p in outputs)),
                    sheet=sheet.id, refs=[str(p) for p in outputs], nets=[name]))
        # ERC-011: input without any driver (legacy R2 / doc ERC-02)
        if any(etype == "input" for etype in etypes) and name not in port_nets:
            if not any(etype in DRIVER_ETYPES for etype in etypes):
                inputs = [pin for pin, etype in zip(pins, etypes) if etype == "input"]
                findings.append(model.violation(
                    "ERC-011", "warning",
                    "sheet %s: input pin(s) %s on net %r have no driver "
                    "(output/power_in/passive/bidirectional absent)"
                    % (sheet.id, ", ".join(str(p) for p in inputs), name),
                    sheet=sheet.id, refs=[str(p) for p in inputs], nets=[name]))
        # ERC-012 / ERC-013: power conflict / undriven power net
        power = [pin for pin, etype in zip(pins, etypes) if etype == "power_in"]
        if power:
            has_passive = any(etype == "passive" for etype in etypes)
            if len(power) >= 2 and not has_passive:
                findings.append(model.violation(
                    "ERC-012", "error",
                    "sheet %s: net %r ties %d power_in pins together without a "
                    "passive isolation (%s)"
                    % (sheet.id, name, len(power), ", ".join(str(p) for p in power)),
                    sheet=sheet.id, refs=[str(p) for p in power], nets=[name]))
            elif all(etype in ("power_in", "no_connect") for etype in etypes) \
                    and name not in port_nets:
                findings.append(model.violation(
                    "ERC-013", "warning",
                    "sheet %s: power net %r has no driving pin (only power_in/"
                    "no_connect)" % (sheet.id, name),
                    sheet=sheet.id, refs=[str(p) for p in power], nets=[name]))
        # ERC-014: no_connect violated (legacy R4 / doc ERC-04)
        nc_pins = [pin for pin, etype in zip(pins, etypes) if etype == "no_connect"]
        if nc_pins and len(pins) >= 2:
            findings.append(model.violation(
                "ERC-014", "error",
                "sheet %s: no_connect pin(s) %s are wired to net %r (%d pins)"
                % (sheet.id, ", ".join(str(p) for p in nc_pins), name, len(pins)),
                sheet=sheet.id, refs=[str(p) for p in nc_pins], nets=[name]))
        if name in nc_names and len(pins) > 1:
            findings.append(model.violation(
                "ERC-014", "error",
                "sheet %s: NC net %r connects %d pins; an NC net must stay isolated"
                % (sheet.id, name, len(pins)),
                sheet=sheet.id, refs=[str(p) for p in pins], nets=[name]))
        # ERC-016: tri-state output tied to a power rail (legacy R5)
        tri = [pin for pin, kind in zip(pins, kinds) if kind in TRI_KINDS]
        if tri and any(etype == "power_in" for etype in etypes):
            rest = [pin for pin, kind in zip(pins, kinds) if kind not in TRI_KINDS]
            rest_etypes = [etype for pin, etype in zip(pins, etypes)
                           if pin not in tri]
            if rest and all(etype == "power_in" for etype in rest_etypes):
                findings.append(model.violation(
                    "ERC-016", "error",
                    "sheet %s: tri-state/gate output(s) %s tie directly to a power "
                    "rail on net %r"
                    % (sheet.id, ", ".join(str(p) for p in tri), name),
                    sheet=sheet.id, refs=[str(p) for p in tri], nets=[name]))


def _check_ports(sheet: ir.Sheet, findings: list[dict[str, Any]]) -> None:
    net_names = {net.name for net in sheet.nets}
    seen: dict[str, int] = {}
    for port in sheet.ports:
        seen[port.name] = seen.get(port.name, 0) + 1
        if port.net not in net_names:
            findings.append(model.violation(
                "ERC-017", "error",
                "sheet %s: port %r references missing net %r"
                % (sheet.id, port.name, port.net),
                sheet=sheet.id, nets=[port.net], refs=[port.name]))
    for name, count in seen.items():
        if count > 1:
            findings.append(model.violation(
                "ERC-018", "warning",
                "sheet %s: port name %r declared %d times"
                % (sheet.id, name, count),
                sheet=sheet.id, refs=[name]))


def run(design: ir.Design | Mapping[str, Any], symbols: Any = None,
        config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Run ERC over every sheet of *design*.

    ``symbols`` is a SymbolSpec registry (mapping/list/None).  When it is empty
    only structural rules run (unknown-kind / etype rules are skipped); this is
    reported through ``checked.symbols`` so callers cannot mistake it for a
    fully symbol-aware ERC pass.
    """
    d = model.as_design(design)
    reg = model.as_symbols(symbols)
    findings: list[dict[str, Any]] = []
    stats = {"sheets": len(d.sheets), "components": 0, "nets": 0, "pins": 0,
             "symbols": len(reg)}
    for sheet in d.sheets:
        stats["components"] += len(sheet.components)
        stats["nets"] += len(sheet.nets)
        stats["pins"] += sum(len(net.pins) for net in sheet.nets)
        open_ports = bool(d.styles.get("open_ports"))
        _check_component_names(sheet, findings)
        _check_symbols(sheet, reg, findings)
        _check_net_names(sheet, findings)
        occurrences = _check_pin_membership(sheet, reg, findings)
        _check_unconnected_pins(sheet, reg, occurrences, findings)
        _check_nets(sheet, reg, findings, open_ports=open_ports)
        _check_ports(sheet, findings)
    findings.sort(key=model.finding_sort_key)
    errors, warnings = model.split_findings(findings)
    return {"errors": errors, "warnings": warnings,
            "checked": stats, "rules": list(RULES),
            "status": "pass" if not errors else "fail"}


__all__ = ["RULES", "ETYPE_VALUES", "DRIVER_ETYPES", "run"]
