#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Block-level behavioural interface contracts for abstract IC/system diagrams.

These families are single-symbol or small block diagrams (PLL, ADC, DAC, AGC,
superheterodyne receiver, ...).  They have no transistor-level executable
model, so ELEC/DRC alone cannot catch a swapped control pin or a broken signal
chain.  This module checks:

* expected block kinds / count;
* every external port is wired to the correct block pin role;
* every internal inter-stage link connects the right output pin to the right
  input pin (signal-flow direction);
* every block pin is accounted for by a port, an inter-stage link or a shared
  ground/return — no silently unverified pin.
"""
from __future__ import annotations
from typing import Any, Iterable, Mapping

# family -> {
#   comps: ref -> expected type token,
#   ports: port name -> "Ref.pin",
#   links: [(("RefA", "pinA"), ("RefB", "pinB")), ...],
#   common: [(("RefA","pinA"), ("RefB","pinB")), ...] optional same-net groups
# }
SPECS: dict[str, dict[str, Any]] = {
    "mixer_chain": {
        "comps": {"U1": "MIXER", "U2": "FILTER"},
        "ports": {"IN": "U1.rf", "LO": "U1.lo", "OUT": "U2.2"},
        "links": [(("U1", "if"), ("U2", "1"))],
    },
    "dac_chain": {
        "comps": {"U1": "DAC", "U2": "FILTER"},
        "ports": {"D": "U1.in", "CLK": "U1.clk", "VREF": "U1.ref",
                  "OUT": "U2.2"},
        "links": [(("U1", "out"), ("U2", "1"))],
    },
    "pll_simple": {
        "comps": {"U1": "PLL"},
        "ports": {"REF": "U1.ref", "FB": "U1.fb", "OUT": "U1.out",
                  "VT": "U1.vtune"},
        "links": [],
    },
    "adc_simple": {
        "comps": {"U1": "ADC"},
        "ports": {"IN": "U1.in", "CLK": "U1.clk", "VREF": "U1.ref",
                  "D": "U1.out"},
        "links": [],
    },
    "ram_block2": {
        "comps": {"U1": "MEM"},
        "ports": {"ADDR": "U1.addr", "WE": "U1.we", "DIN": "U1.din",
                  "DOUT": "U1.dout"},
        "links": [],
    },
    "levelshifter_block": {
        "comps": {"U1": "LEVEL_SHIFTER"},
        "ports": {"IN": "U1.in", "OUT": "U1.out",
                  "VCCA": "U1.vcca", "VCCB": "U1.vccb"},
        "links": [],
    },
    "peakdet_block": {
        "comps": {"U1": "PEAK_DET"},
        "ports": {"IN": "U1.in", "OUT": "U1.out", "GND": "U1.gnd"},
        "links": [],
    },
    "logamp_block": {
        "comps": {"U1": "LOGAMP"},
        "ports": {"IN": "U1.in", "OUT": "U1.out"},
        "links": [],
    },
    "agc_block": {
        "comps": {"U1": "AGC"},
        "ports": {"IN": "U1.in", "CTRL": "U1.ctrl", "OUT": "U1.out",
                  "GND": "U1.gnd"},
        "links": [],
    },
    "vga_block": {
        "comps": {"U1": "VGA"},
        "ports": {"INP": "U1.inp", "INN": "U1.inn", "OUT": "U1.out"},
        "links": [],
    },
    "mult_block": {
        "comps": {"U1": "MULT"},
        "ports": {"X": "U1.in1", "Y": "U1.in2", "Z": "U1.out"},
        "links": [],
    },
    "vco_block": {
        "comps": {"U1": "VCO"},
        "ports": {"VT": "U1.vin", "VCC": "U1.vcc", "GND": "U1.gnd",
                  "OUT": "U1.out"},
        "links": [],
    },
    "osc_block": {
        "comps": {"U1": "OSCILLATOR"},
        "ports": {"EN": "U1.en", "VCC": "U1.vcc", "GND": "U1.gnd",
                  "OUT": "U1.out"},
        "links": [],
    },
    "ota_block": {
        "comps": {"U1": "OTA"},
        "ports": {"INP": "U1.inp", "INN": "U1.inn", "IABC": "U1.iabc",
                  "OUT": "U1.out"},
        "links": [],
    },
    "ota_chain": {
        "comps": {"U1": "OTA", "U2": "FILTER"},
        "ports": {"INP": "U1.inp", "INN": "U1.inn", "AB": "U1.iabc",
                  "OUT": "U2.2"},
        "links": [(("U1", "out"), ("U2", "1"))],
    },
    "superhet": {
        "comps": {"U1": "MIXER", "U2": "FILTER", "U3": "MIXER",
                  "U4": "FILTER"},
        "ports": {"RF": "U1.rf", "LO1": "U1.lo", "LO2": "U3.lo",
                  "OUT": "U4.2"},
        "links": [(("U1", "if"), ("U2", "1")),
                  (("U2", "2"), ("U3", "rf")),
                  (("U3", "if"), ("U4", "1"))],
    },
    "afe_simple": {
        "comps": {"U1": "FILTER", "U2": "ADC"},
        "ports": {"IN": "U1.1", "CLK": "U2.clk", "VREF": "U2.ref",
                  "DOUT": "U2.out"},
        "links": [(("U1", "2"), ("U2", "in"))],
    },
    "product_det": {
        "comps": {"U1": "MULT", "U2": "FILTER"},
        "ports": {"RF": "U1.in1", "LO": "U1.in2", "OUT": "U2.2"},
        "links": [(("U1", "out"), ("U2", "1"))],
    },
    "filter_load": {
        "comps": {"Vin": "V", "U1": "FILTER", "RL": "R"},
        "ports": {"IN": "Vin.1", "OUT": "U1.2"},
        "links": [(("Vin", "1"), ("U1", "1")),
                  (("U1", "2"), ("RL", "1"))],
        "common": [(("Vin", "2"), ("RL", "2"))],
    },
}

BEHAVIORAL_FAMILIES = tuple(SPECS)


def _ref_pin(spec: str) -> tuple[str, str]:
    ref, _, pin = str(spec).partition(".")
    return ref, pin


def _pins_of(item: Mapping[str, Any]) -> dict[str, str]:
    pins = item.get("pins")
    if isinstance(pins, Mapping) and pins:
        return {str(k): str(v) for k, v in pins.items()}
    nodes = item.get("nodes")
    if isinstance(nodes, Iterable) and not isinstance(nodes, (str, bytes)):
        nodes = list(nodes)
        if len(nodes) >= 2:
            return {str(i + 1): str(n) for i, n in enumerate(nodes)}
    return {}


def _index(netlist: Iterable[Mapping[str, Any]]):
    comps: dict[str, dict[str, Any]] = {}
    pins: dict[str, dict[str, str]] = {}
    ports: dict[str, str] = {}
    for item in netlist:
        if not isinstance(item, Mapping):
            continue
        typ = str(item.get("type") or "").upper()
        ref = str(item.get("name") or "")
        if typ == "PORT":
            nodes = item.get("nodes") or []
            if ref and nodes:
                ports[ref] = str(nodes[0])
            continue
        if not ref:
            continue
        comps[ref] = {"type": typ, "item": dict(item)}
        pins[ref] = _pins_of(item)
    return comps, pins, ports


def check(family: str, netlist: Iterable[Mapping[str, Any]]) -> tuple[bool, str]:
    spec = SPECS.get(family)
    if spec is None:
        return False, "no behavioural contract for %s" % family
    items = list(netlist)
    comps, pins, ports = _index(items)
    probs: list[str] = []

    want_comps: dict[str, str] = spec["comps"]
    if set(comps) != set(want_comps):
        probs.append("blocks %s != expected %s" % (sorted(comps), sorted(want_comps)))
    for ref, typ in want_comps.items():
        if ref in comps and comps[ref]["type"] != typ:
            probs.append("%s type %s != %s" % (ref, comps[ref]["type"], typ))

    covered: set[tuple[str, str]] = set()

    def net_of(spec_str: str):
        ref, pin = _ref_pin(spec_str)
        if ref not in pins or pin not in pins[ref]:
            probs.append("missing %s.%s" % (ref, pin))
            return None
        covered.add((ref, pin))
        return pins[ref][pin]

    want_ports: dict[str, str] = spec["ports"]
    if set(ports) != set(want_ports):
        probs.append("ports %s != expected %s" % (sorted(ports), sorted(want_ports)))
    for pname, target in want_ports.items():
        if pname not in ports:
            continue
        pnet = ports[pname]
        tnet = net_of(target)
        if tnet is None or pnet != tnet:
            probs.append("port %s net %r != %s net %r" % (pname, pnet, target, tnet))

    for a, b in spec.get("links", []):
        an = net_of("%s.%s" % a)
        bn = net_of("%s.%s" % b)
        if an is None or bn is None or an != bn:
            probs.append("link %s.%s(%r) != %s.%s(%r)" % (a[0], a[1], an, b[0], b[1], bn))

    for a, b in spec.get("common", []):
        an = net_of("%s.%s" % a)
        bn = net_of("%s.%s" % b)
        if an is None or bn is None or an != bn:
            probs.append("common %s.%s(%r) != %s.%s(%r)" % (a[0], a[1], an, b[0], b[1], bn))

    # every pin on every expected block must be covered by the contract
    for ref in want_comps:
        for pin in pins.get(ref, {}):
            if (ref, pin) not in covered:
                probs.append("unverified pin %s.%s" % (ref, pin))

    return not probs, "; ".join(probs[:4])


__all__ = ["SPECS", "BEHAVIORAL_FAMILIES", "check"]