#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Random legal-spec generator for the v2 verification corpus.

Every emitted spec is a *legacy netlist spec* (the same input format as the 42
golden specs) built from a small set of electrically meaningful textbook
topologies: RC ladders, voltage dividers, BJT bias networks, differential
pairs, Wheatstone bridges, parallel RC loads and two-stage RC filters.

"Legal" means:

* component names unique;
* every component has the pin count required by its kind and uses the
  canonical node order of ``schc.frontend.NODE_ORDER``;
* every net has at least two pin endpoints (no floating pin by construction);
* every ``port_names`` entry references an existing node.

The generator is deterministic for a given seed, so the 200-spec acceptance run
is reproducible.
"""
from __future__ import annotations

import random
from typing import Any, Iterable, Mapping, Sequence

RESISTORS = ("1k", "1.5k", "2.2k", "3.3k", "4.7k", "6.8k", "10k", "15k",
             "22k", "33k", "47k", "68k", "100k")
CAPS = ("1n", "2.2n", "4.7n", "10n", "22n", "47n", "100n", "220n", "1u",
        "2.2u", "4.7u", "10u")
VOLTS = (3.3, 5.0, 9.0, 12.0, 15.0, 24.0)

# kind -> nodes order used by schc.frontend.NODE_ORDER
KIND_NODES: dict[str, tuple[str, ...]] = {
    "R": ("1", "2"), "C": ("1", "2"), "L": ("1", "2"),
    "V": ("1", "2"), "I": ("1", "2"),
    "Q_npn": ("C", "B", "E"), "Q_pnp": ("C", "B", "E"),
    "M_nmos": ("D", "G", "S"), "M_pmos": ("D", "G", "S"),
}


def _el(etype: str, name: str, nodes: Sequence[str], value: Any = None,
        **kw: Any) -> dict[str, Any]:
    item: dict[str, Any] = {"type": etype, "name": name,
                            "nodes": [str(n) for n in nodes]}
    if value is not None:
        item["value"] = value
    item.update(kw)
    return item


def _rc_ladder(rng: random.Random, n: int) -> dict[str, Any]:
    nodes = ["VIN"] + ["N%d" % (i + 1) for i in range(n)]
    elements = [_el("V", "V1", ["VIN", "0"], rng.choice(VOLTS))]
    for i in range(n):
        elements.append(_el("R", "R%d" % (i + 1), [nodes[i], nodes[i + 1]],
                            rng.choice(RESISTORS)))
        elements.append(_el("C", "C%d" % (i + 1), [nodes[i + 1], "0"],
                            rng.choice(CAPS)))
    return {"netlist": elements,
            "port_names": {"VIN": "IN", nodes[-1]: "OUT"},
            "open_ports": True}


def _divider(rng: random.Random) -> dict[str, Any]:
    elements = [_el("V", "V1", ["VIN", "0"], rng.choice(VOLTS)),
                _el("R", "R1", ["VIN", "MID"], rng.choice(RESISTORS)),
                _el("R", "R2", ["MID", "0"], rng.choice(RESISTORS))]
    if rng.random() < 0.5:
        elements.append(_el("C", "C1", ["MID", "0"], rng.choice(CAPS)))
    return {"netlist": elements,
            "port_names": {"VIN": "IN", "MID": "OUT"},
            "open_ports": True}


def _bjt_bias(rng: random.Random, pnp: bool = False) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VCC", "0"], rng.choice(VOLTS)),
        _el("R", "R1", ["VCC", "B"], rng.choice(RESISTORS)),
        _el("R", "R2", ["B", "0"], rng.choice(RESISTORS)),
        _el("R", "RC", ["VCC", "C"], rng.choice(RESISTORS)),
        _el("R", "RE", ["E", "0"], rng.choice(RESISTORS)),
        _el("Q", "Q1", ["C", "B", "E"], None,
            polarity="pnp" if pnp else "npn"),
    ]
    return {"netlist": elements,
            "port_names": {"B": "VB", "C": "VC"}, "open_ports": True}


def _diff_pair(rng: random.Random) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VCC", "0"], rng.choice(VOLTS)),
        _el("I", "I1", ["TAIL", "0"], "1m"),
        _el("M", "M1", ["D1", "G1", "TAIL"], None, polarity="nmos"),
        _el("M", "M2", ["D2", "G2", "TAIL"], None, polarity="nmos"),
        _el("R", "RD1", ["VCC", "D1"], rng.choice(RESISTORS)),
        _el("R", "RD2", ["VCC", "D2"], rng.choice(RESISTORS)),
        _el("R", "RG1", ["G1", "0"], rng.choice(RESISTORS)),
        _el("R", "RG2", ["G2", "0"], rng.choice(RESISTORS)),
    ]
    return {"netlist": elements,
            "port_names": {"G1": "IN+", "G2": "IN-", "D1": "OUT+",
                           "D2": "OUT-"}, "open_ports": True}


def _bridge(rng: random.Random) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VIN", "0"], rng.choice(VOLTS)),
        _el("R", "R1", ["VIN", "A"], rng.choice(RESISTORS)),
        _el("R", "R2", ["A", "0"], rng.choice(RESISTORS)),
        _el("R", "R3", ["VIN", "B"], rng.choice(RESISTORS)),
        _el("R", "R4", ["B", "0"], rng.choice(RESISTORS)),
    ]
    return {"netlist": elements,
            "port_names": {"VIN": "IN", "A": "OUT+", "B": "OUT-"},
            "open_ports": True}


def _parallel_rc(rng: random.Random) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VIN", "0"], rng.choice(VOLTS)),
        _el("R", "R1", ["VIN", "0"], rng.choice(RESISTORS)),
        _el("C", "C1", ["VIN", "0"], rng.choice(CAPS)),
    ]
    if rng.random() < 0.5:
        elements.append(_el("R", "R2", ["VIN", "0"], rng.choice(RESISTORS)))
    return {"netlist": elements, "port_names": {"VIN": "IN"}, "open_ports": True}


def _two_stage(rng: random.Random) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VIN", "0"], rng.choice(VOLTS)),
        _el("R", "R1", ["VIN", "N1"], rng.choice(RESISTORS)),
        _el("C", "C1", ["N1", "0"], rng.choice(CAPS)),
        _el("R", "R2", ["N1", "N2"], rng.choice(RESISTORS)),
        _el("C", "C2", ["N2", "0"], rng.choice(CAPS)),
    ]
    if rng.random() < 0.5:
        elements.append(_el("R", "RL", ["N2", "0"], rng.choice(RESISTORS)))
    return {"netlist": elements,
            "port_names": {"VIN": "IN", "N2": "OUT"}, "open_ports": True}


def _transistor_switch(rng: random.Random, pmos: bool = False) -> dict[str, Any]:
    elements = [
        _el("V", "V1", ["VCC", "0"], rng.choice(VOLTS)),
        _el("V", "V2", ["IN", "0"], 3.3),
        _el("R", "R1", ["VCC", "D"], rng.choice(RESISTORS)),
        _el("M", "M1", ["D", "IN", "0"], None,
            polarity="pmos" if pmos else "nmos"),
    ]
    return {"netlist": elements,
            "port_names": {"IN": "IN", "D": "OUT"}, "open_ports": True}


_BUILDERS = ("ladder", "divider", "bjt", "diff", "bridge", "parallel",
             "twostage", "switch")


def generate_one(rng: random.Random, index: int) -> dict[str, Any]:
    """Generate one legal spec; deterministic for a given RNG state."""
    archetype = _BUILDERS[index % len(_BUILDERS)]
    if archetype == "ladder":
        spec = _rc_ladder(rng, 1 + (index % 4))
    elif archetype == "divider":
        spec = _divider(rng)
    elif archetype == "bjt":
        spec = _bjt_bias(rng, pnp=(index % 16 == 2))
    elif archetype == "diff":
        spec = _diff_pair(rng)
    elif archetype == "bridge":
        spec = _bridge(rng)
    elif archetype == "parallel":
        spec = _parallel_rc(rng)
    elif archetype == "twostage":
        spec = _two_stage(rng)
    else:
        spec = _transistor_switch(rng, pmos=(index % 32 == 7))
    spec = dict(spec)
    spec["id"] = "RND%04d" % index
    spec["generator"] = {"archetype": archetype, "seed_index": index}
    return spec


def generate(count: int = 200, seed: int = 20261203) -> list[dict[str, Any]]:
    """Generate *count* legal specs (deterministic for *seed*)."""
    if count <= 0:
        raise ValueError("count must be positive")
    rng = random.Random(seed)
    return [generate_one(rng, i + 1) for i in range(count)]


def check(specs: Iterable[Mapping[str, Any]]) -> list[str]:
    """Return structural problems; empty means every spec is legal."""
    from .corpus import validate_structure
    problems: list[str] = []
    seen: set[str] = set()
    for idx, spec in enumerate(specs):
        if not isinstance(spec, Mapping):
            problems.append("spec[%d] is not an object" % idx)
            continue
        spec_id = str(spec.get("id") or idx)
        if spec_id in seen:
            problems.append("duplicate spec id %s" % spec_id)
        seen.add(spec_id)
        for error in validate_structure(spec):
            problems.append("%s: %s" % (spec_id, error))
    return problems


__all__ = ["KIND_NODES", "RESISTORS", "CAPS", "generate_one", "generate", "check"]
