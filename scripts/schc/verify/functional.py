#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Functional verification for gate/MSI netlists (FUNC-*).

This module is deliberately independent of placement, routing and symbol
drawing.  It evaluates the *input netlist* itself:

* combinational truth tables for gates, HA/FA, MUX/MUX8, decoders/encoders,
  DEMUX, ADD4 and CMP;
* cycle/state simulation for DFF/JKFF/TFF/DLatch/SRG/COUNTER/SHIFT_REG;
* deterministic reporting so a broken topology (for example the old five-NAND
  half adder whose carry was inverted) is rejected before rendering.

It is not an analog SPICE engine; analog/large-signal circuits are covered by
the ELEC-* contract and family structural contracts.
"""
from __future__ import annotations

import itertools
from collections import defaultdict
from typing import Any, Callable, Iterable, Mapping

from ..frontend import kind_for, pin_nodes

# Netlist node order for gate/MSI items supplied without explicit ``pins``.
PIN_ORDERS: dict[str, tuple[str, ...]] = {
    "AND": ("in1", "in2", "out"), "OR": ("in1", "in2", "out"),
    "NAND": ("in1", "in2", "out"), "NOR": ("in1", "in2", "out"),
    "XOR": ("in1", "in2", "out"), "XNOR": ("in1", "in2", "out"),
    "NOT": ("in", "out"), "BUFFER": ("in", "out"),
    "AND3": ("in1", "in2", "in3", "out"), "OR3": ("in1", "in2", "in3", "out"),
    "NAND3": ("in1", "in2", "in3", "out"), "NOR3": ("in1", "in2", "in3", "out"),
    "XOR3": ("in1", "in2", "in3", "out"),
    "HA": ("a", "b", "s", "cout"), "FA": ("a", "b", "cin", "s", "cout"),
    "MUX": ("d0", "d1", "d2", "d3", "s0", "s1", "y"),
    "MUX4": ("d0", "d1", "d2", "d3", "s0", "s1", "y"),
    "MUX8": ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7",
             "s0", "s1", "s2", "y"),
    "DEMUX": ("x", "s0", "s1", "s2", "y0", "y1", "y2", "y3",
              "y4", "y5", "y6", "y7"),
    "DECODER_3_8": ("a0", "a1", "a2", "y0", "y1", "y2", "y3",
                    "y4", "y5", "y6", "y7"),
    "ENCODER_8_3": ("i0", "i1", "i2", "i3", "i4", "i5", "i6", "i7",
                    "y0", "y1", "y2"),
    "DEC": ("a0", "a1", "a2", "y0", "y1", "y2", "y3"),
    "ENC": ("i0", "i1", "i2", "i3", "y0", "y1"),
    "ADD4": ("a0", "a1", "a2", "a3", "b0", "b1", "b2", "b3",
             "cin", "cout", "s0", "s1", "s2", "s3"),
    "CMP": ("in1", "in2", "out"),
    "TRI": ("in", "en", "out"), "SCHMITT": ("in", "out"),
    "BUS_XCVR": ("a0", "a1", "a2", "a3", "b0", "b1", "b2", "b3", "dir", "oe"),
    "CLK_DIV": ("clk", "q", "rst"),
    "DFF": ("d", "clk", "q", "qn"), "DFF_NEG": ("d", "clk", "q", "qn"),
    "DFF_EN": ("d", "clk", "en", "q", "qn"),
    "JKFF": ("j", "k", "clk", "q", "qn"), "TFF": ("t", "clk", "q", "qn"),
    "DLatch": ("d", "en", "q", "qn"),
    "SRG": ("ser", "clk", "clr", "qa", "qb"),
    "COUNTER": ("clk", "clr", "q0", "q1", "q2", "q3"),
    "SHIFT_REG": ("din", "clk", "clr", "q0", "q1", "q2", "q3"),
}

_SEQ_KINDS = {"DFF", "DFF_NEG", "DFF_EN", "JKFF", "TFF", "DLatch", "SRG",
              "COUNTER", "SHIFT_REG", "CLK_DIV"}


def components(netlist: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Normalize raw netlist items into ``{ref, kind, pins, params}``."""
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(netlist):
        if not isinstance(item, Mapping):
            continue
        etype = str(item.get("type", ""))
        if etype.upper() in ("PORT", "RAIL", "TP", "PROBE", "NC", "BUS"):
            continue
        kind = kind_for(dict(item))
        ref = str(item.get("name") or "U%d" % (idx + 1))
        pins: dict[str, str] = {}
        explicit = item.get("pins")
        if isinstance(explicit, Mapping) and explicit:
            pins = {str(k): str(v) for k, v in explicit.items()}
        else:
            nodes = [str(n) for n in (item.get("nodes") or [])]
            order = PIN_ORDERS.get(kind) or PIN_ORDERS.get(etype.upper())
            if order:
                pins = {name: nodes[i] for i, name in enumerate(order)
                        if i < len(nodes)}
            elif nodes:
                pins = {name: node for name, node in pin_nodes(dict(item), kind)}
        if not pins:
            continue
        out.append({"ref": ref, "kind": kind, "pins": pins,
                    "params": dict(item.get("params") or {}),
                    "item": dict(item)})
    return out


def _val(vals: Mapping[str, Any], net: str | None) -> int | None:
    if net is None or net not in vals:
        return None
    v = vals[net]
    if isinstance(v, (bool, int)):
        return int(v)
    return 1 if v else 0


def _set(vals: dict[str, Any], net: str | None, value: int) -> bool:
    if net is None or vals.get(net) == value:
        return False
    vals[net] = value
    return True


def _eval_comb_once(comps: list[dict[str, Any]], vals: dict[str, Any]) -> bool:
    changed = False
    for comp in comps:
        kind = comp["kind"]
        if kind not in PIN_ORDERS:
            continue
        p = comp["pins"]

        if kind in ("AND", "OR", "NAND", "NOR", "XOR", "XNOR"):
            a, b = _val(vals, p.get("in1")), _val(vals, p.get("in2"))
            out = p.get("out")
            if a is None or b is None or out is None or out in vals:
                continue
            if kind == "AND": v = a & b
            elif kind == "OR": v = a | b
            elif kind == "NAND": v = 1 - (a & b)
            elif kind == "NOR": v = 1 - (a | b)
            elif kind == "XOR": v = a ^ b
            else: v = 1 - (a ^ b)
            changed |= _set(vals, out, v)
        elif kind in ("NOT", "BUFFER"):
            a = _val(vals, p.get("in"))
            out = p.get("out")
            if a is None or out is None or out in vals:
                continue
            changed |= _set(vals, out, (1 - a) if kind == "NOT" else a)
        elif kind in ("AND3", "OR3", "NAND3", "NOR3", "XOR3"):
            xs = [_val(vals, p.get(k)) for k in ("in1", "in2", "in3")]
            out = p.get("out")
            if any(x is None for x in xs) or out is None or out in vals:
                continue
            a, b, c = xs
            if kind == "AND3": v = a & b & c
            elif kind == "OR3": v = a | b | c
            elif kind == "NAND3": v = 1 - (a & b & c)
            elif kind == "NOR3": v = 1 - (a | b | c)
            else: v = a ^ b ^ c
            changed |= _set(vals, out, v)
        elif kind in ("MUX", "MUX4", "MUX8"):
            out = p.get("y")
            if out is None or out in vals:
                continue
            if kind == "MUX8":
                ss = [_val(vals, p.get("s%d" % k)) for k in range(3)]
                if any(x is None for x in ss):
                    continue
                idx = (ss[0] << 2) | (ss[1] << 1) | ss[2]
            else:
                ss = [_val(vals, p.get("s%d" % k)) for k in range(2)]
                if any(x is None for x in ss):
                    continue
                idx = (ss[0] << 1) | ss[1]
            inp = _val(vals, p.get("d%d" % idx))
            if inp is not None:
                changed |= _set(vals, out, inp)
        elif kind == "HA":
            a, b = _val(vals, p.get("a")), _val(vals, p.get("b"))
            if a is None or b is None:
                continue
            if p.get("s") not in vals and p.get("s") is not None:
                changed |= _set(vals, p.get("s"), a ^ b)
            if p.get("cout") is not None and p.get("cout") not in vals:
                changed |= _set(vals, p.get("cout"), a & b)
        elif kind == "FA":
            a, b, ci = (_val(vals, p.get(k)) for k in ("a", "b", "cin"))
            if a is None or b is None or ci is None:
                continue
            if p.get("s") is not None and p.get("s") not in vals:
                changed |= _set(vals, p.get("s"), a ^ b ^ ci)
            if p.get("cout") is not None and p.get("cout") not in vals:
                changed |= _set(vals, p.get("cout"),
                                (a & b) | (b & ci) | (a & ci))
        elif kind == "DECODER_3_8":
            aa = [_val(vals, p.get("a%d" % k)) for k in range(3)]
            if any(x is None for x in aa):
                continue
            idx = aa[0] + 2 * aa[1] + 4 * aa[2]
            for k in range(8):
                out = p.get("y%d" % k)
                if out is not None and out not in vals:
                    changed |= _set(vals, out, 1 if k == idx else 0)
        elif kind == "DEC":
            aa = [_val(vals, p.get("a%d" % k)) for k in range(3)]
            if any(x is None for x in aa):
                continue
            # a2 is active-high disable on the 3-address DEC symbol.
            idx = aa[0] + 2 * aa[1]
            for k in range(4):
                out = p.get("y%d" % k)
                if out is not None and out not in vals:
                    changed |= _set(vals, out,
                                    0 if aa[2] else (1 if k == idx else 0))
        elif kind == "ENCODER_8_3":
            xs = [_val(vals, p.get("i%d" % k)) for k in range(8)]
            if any(x is None for x in xs):
                continue
            active = [k for k, x in enumerate(xs) if x]
            idx = active[0] if active else 0  # lowest-numbered active input
            for j in range(3):
                out = p.get("y%d" % j)
                if out is not None and out not in vals:
                    changed |= _set(vals, out, (idx >> j) & 1)
        elif kind == "ENC":
            xs = [_val(vals, p.get("i%d" % k)) for k in range(4)]
            if any(x is None for x in xs):
                continue
            active = [k for k, x in enumerate(xs) if x]
            idx = active[0] if active else 0
            for j in range(2):
                out = p.get("y%d" % j)
                if out is not None and out not in vals:
                    changed |= _set(vals, out, (idx >> j) & 1)
        elif kind == "DEMUX":
            x = _val(vals, p.get("x"))
            ss = [_val(vals, p.get("s%d" % k)) for k in range(3)]
            if x is None or any(s is None for s in ss):
                continue
            idx = ss[0] + 2 * ss[1] + 4 * ss[2]
            for k in range(8):
                out = p.get("y%d" % k)
                if out is not None and out not in vals:
                    changed |= _set(vals, out, x if k == idx else 0)
        elif kind == "ADD4":
            aa = [_val(vals, p.get("a%d" % k)) for k in range(4)]
            bb = [_val(vals, p.get("b%d" % k)) for k in range(4)]
            ci = _val(vals, p.get("cin"))
            if any(x is None for x in aa + bb) or ci is None:
                continue
            total = sum((aa[k] + bb[k]) << k for k in range(4)) + ci
            for k in range(4):
                out = p.get("s%d" % k)
                if out is not None and out not in vals:
                    changed |= _set(vals, out, (total >> k) & 1)
            if p.get("cout") is not None and p.get("cout") not in vals:
                changed |= _set(vals, p.get("cout"), (total >> 4) & 1)
        elif kind in ("TRI", "SCHMITT"):
            a = _val(vals, p.get("in"))
            out = p.get("out")
            if a is None or out is None or out in vals:
                continue
            if kind == "SCHMITT":
                changed |= _set(vals, out, a)
            else:
                en = _val(vals, p.get("en"))
                if en is not None:
                    changed |= _set(vals, out, a if en else 2)  # 2 = high-Z
        elif kind == "BUS_XCVR":
            oe = _val(vals, p.get("oe"))
            dr = _val(vals, p.get("dir"))
            if oe is None or dr is None:
                continue
            if oe == 0:
                for k in range(4):
                    for side in ("a", "b"):
                        out = p.get("%s%d" % (side, k))
                        if out is not None and out not in vals:
                            changed |= _set(vals, out, 2)  # high-Z
            elif dr == 0:  # A -> B
                for k in range(4):
                    src = _val(vals, p.get("a%d" % k))
                    out = p.get("b%d" % k)
                    if src is not None and out is not None and out not in vals:
                        changed |= _set(vals, out, src)
            else:          # B -> A
                for k in range(4):
                    src = _val(vals, p.get("b%d" % k))
                    out = p.get("a%d" % k)
                    if src is not None and out is not None and out not in vals:
                        changed |= _set(vals, out, src)
        elif kind == "CMP":
            a, b = _val(vals, p.get("in1")), _val(vals, p.get("in2"))
            out = p.get("out")
            if a is None or b is None or out is None or out in vals:
                continue
            changed |= _set(vals, out, 1 if a > b else 0)
    return changed


def _aliases(netlist: Iterable[Mapping[str, Any]]) -> dict[str, str]:
    """Port name -> internal net name (only when they differ)."""
    out: dict[str, str] = {}
    for item in netlist:
        if str(item.get("type", "")).upper() != "PORT":
            continue
        nodes = [str(n) for n in (item.get("nodes") or [])]
        if not nodes:
            pins = item.get("pins") or {}
            nodes = [str(v) for v in pins.values()]
        if nodes:
            out[str(item.get("name"))] = nodes[0]
    return out


def evaluate(netlist: Iterable[Mapping[str, Any]],
             inputs: Mapping[str, int] | None = None,
             max_rounds: int = 100) -> dict[str, Any]:
    """Evaluate a combinational gate/MSI netlist.

    ``inputs`` may use port names or internal net names.  Returns all resolved
    net values plus port aliases.  Unknown nets are simply absent; callers
    should treat an absent expected output as FAIL.
    """
    nl = list(netlist)
    comps = components(nl)
    vals: dict[str, Any] = {}
    for key, value in (inputs or {}).items():
        vals[str(key)] = int(value) & 1
    aliases = _aliases(nl)
    # If caller used a port name, mirror it to the underlying net (and back).
    for port, net in aliases.items():
        if port in vals and net not in vals:
            vals[net] = vals[port]
    for _ in range(max_rounds):
        if not _eval_comb_once(comps, vals):
            break
    for port, net in aliases.items():
        if net in vals and port not in vals:
            vals[port] = vals[net]
    return vals


def verify_combinational(netlist: Iterable[Mapping[str, Any]],
                         input_names: Iterable[str],
                         expected: Callable[[dict[str, int]], Mapping[str, int]],
                         exhaustive: bool = True
                         ) -> dict[str, Any]:
    """Check a combinational netlist against an expected output function."""
    nl = list(netlist)
    ins = list(input_names)
    vectors = list(itertools.product((0, 1), repeat=len(ins)))
    if not exhaustive and len(vectors) > 64:
        vectors = vectors[:64]
    failures: list[dict[str, Any]] = []
    for bits in vectors:
        vin = dict(zip(ins, bits))
        vals = evaluate(nl, vin)
        want = dict(expected(vin))
        for key, target in want.items():
            target_v = int(target) if isinstance(target, (bool, int)) else target
            got = vals.get(key)
            if got != target_v:
                failures.append({"input": vin, "output": key,
                                 "got": got, "want": target_v})
    return {"ok": not failures, "checked": len(vectors),
            "failures": failures[:20],
            "total_failures": len(failures)}


# ---------------------------------------------------------------------------
# sequential simulation
# ---------------------------------------------------------------------------
class SequentialSim:
    """Small deterministic state-machine runner for standard sequential blocks.

    Clock semantics: :meth:`tick` is one active clock edge (rising by default).
    State outputs (Q/Q0..Q3/QA/QB) are available immediately after ``tick``;
    combinational logic around flip-flops is evaluated before each edge.
    """

    def __init__(self, netlist: Iterable[Mapping[str, Any]]):
        self.netlist = list(netlist)
        self.comps = components(self.netlist)
        self.aliases = _aliases(self.netlist)
        self.state: dict[str, Any] = {}
        self._init_state()

    def _init_state(self) -> None:
        for comp in self.comps:
            kind, ref = comp["kind"], comp["ref"]
            if kind == "COUNTER":
                self.state[ref] = 0
            elif kind in ("DFF", "DFF_NEG", "DFF_EN", "JKFF", "TFF"):
                self.state[ref] = {"q": 0}
            elif kind == "DLatch":
                self.state[ref] = {"q": 0}
            elif kind == "SRG":
                self.state[ref] = {"qa": 0, "qb": 0}
            elif kind == "SHIFT_REG":
                self.state[ref] = [0, 0, 0, 0]
            elif kind == "CLK_DIV":
                self.state[ref] = {"q": 0}

    def _inject_state(self, vals: dict[str, Any]) -> None:
        for comp in self.comps:
            kind, ref, p = comp["kind"], comp["ref"], comp["pins"]
            if kind == "COUNTER":
                n = int(self.state[ref]) & 0xF
                for k in range(4):
                    if p.get("q%d" % k) is not None:
                        vals[p["q%d" % k]] = (n >> k) & 1
            elif kind in ("DFF", "DFF_NEG", "DFF_EN", "JKFF", "TFF", "DLatch"):
                q = int(self.state[ref]["q"]) & 1
                if p.get("q") is not None:
                    vals[p["q"]] = q
                if p.get("qn") is not None:
                    vals[p["qn"]] = 1 - q
            elif kind == "SRG":
                for key in ("qa", "qb"):
                    if p.get(key) is not None:
                        vals[p[key]] = int(self.state[ref][key]) & 1
            elif kind == "SHIFT_REG":
                for k in range(4):
                    if p.get("q%d" % k) is not None:
                        vals[p["q%d" % k]] = int(self.state[ref][k]) & 1
            elif kind == "CLK_DIV":
                if p.get("q") is not None:
                    vals[p["q"]] = int(self.state[ref]["q"]) & 1

    def set_inputs(self, inputs: Mapping[str, int]) -> dict[str, Any]:
        vals: dict[str, Any] = {str(k): int(v) & 1 for k, v in inputs.items()}
        for port, net in self.aliases.items():
            if port in vals and net not in vals:
                vals[net] = vals[port]
        self._inject_state(vals)
        comb = [c for c in self.comps if c["kind"] not in _SEQ_KINDS]
        for _ in range(100):
            if not _eval_comb_once(comb, vals):
                break
        for port, net in self.aliases.items():
            if net in vals and port not in vals:
                vals[port] = vals[net]
        return vals

    def step_comb(self, inputs: Mapping[str, int]) -> dict[str, Any]:
        return self.set_inputs(inputs)

    def tick(self, inputs: Mapping[str, int]) -> dict[str, Any]:
        """Apply one active clock edge and return the post-edge net values."""
        pre = self.set_inputs(inputs)
        updates: dict[str, Any] = {}
        for comp in self.comps:
            kind, ref, p = comp["kind"], comp["ref"], comp["pins"]
            if kind == "COUNTER":
                clr = _val(pre, p.get("clr"))
                n = 0 if clr == 1 else (int(self.state[ref]) + 1) & 0xF
                updates[ref] = n
            elif kind in ("DFF", "DFF_NEG", "DFF_EN"):
                if kind == "DFF_EN" and _val(pre, p.get("en")) == 0:
                    updates[ref] = dict(self.state[ref])
                    continue
                d = _val(pre, p.get("d"))
                q = int(self.state[ref]["q"]) if d is None else d
                updates[ref] = {"q": q & 1}
            elif kind == "JKFF":
                j = _val(pre, p.get("j")) or 0
                k = _val(pre, p.get("k")) or 0
                q = int(self.state[ref]["q"]) & 1
                updates[ref] = {"q": ((j & (1 - q)) | ((1 - k) & q)) & 1}
            elif kind == "TFF":
                t = _val(pre, p.get("t")) or 0
                q = int(self.state[ref]["q"]) & 1
                updates[ref] = {"q": (q ^ t) & 1}
            elif kind == "DLatch":
                en = _val(pre, p.get("en")) or 0
                d = _val(pre, p.get("d"))
                q = int(self.state[ref]["q"])
                updates[ref] = {"q": (d if d is not None else q) if en else q}
            elif kind == "SRG":
                clr = _val(pre, p.get("clr"))
                old = self.state[ref]
                if clr == 1:
                    updates[ref] = {"qa": 0, "qb": 0}
                else:
                    ser = _val(pre, p.get("ser")) or 0
                    updates[ref] = {"qa": ser, "qb": int(old["qa"]) & 1}
            elif kind == "SHIFT_REG":
                clr = _val(pre, p.get("clr"))
                if clr == 1:
                    updates[ref] = [0, 0, 0, 0]
                else:
                    din = _val(pre, p.get("din")) or 0
                    old = list(self.state[ref])
                    updates[ref] = [din, old[0], old[1], old[2]]
            elif kind == "CLK_DIV":
                rst = _val(pre, p.get("rst"))
                q = int(self.state[ref]["q"]) & 1
                updates[ref] = {"q": 0 if rst == 1 else (1 - q)}
        self.state.update(updates)
        post = self.set_inputs(inputs)
        return post


def verify_sequential(netlist: Iterable[Mapping[str, Any]],
                      inputs: Callable[[int], Mapping[str, int]],
                      expected: Callable[[int, dict[str, int]], Mapping[str, int]],
                      cycles: int,
                      reset_inputs: Mapping[str, int] | None = None
                      ) -> dict[str, Any]:
    """Run a deterministic cycle sequence against expected outputs.

    ``inputs(cycle)`` supplies inputs for clock edge ``cycle`` (0-based);
    ``expected(cycle, post_edge_values)`` returns required output values.
    ``reset_inputs`` is applied as an asynchronous reset before cycle 0 when
    given (it is merged into the cycle-0 pre-edge inputs by callers that use
    synchronous clear; we keep the helper simple and explicit).
    """
    sim = SequentialSim(netlist)
    failures: list[dict[str, Any]] = []
    if reset_inputs:
        # Pre-edge state application (synchronous clear on cycle 0)
        sim.set_inputs(reset_inputs)
    for cycle in range(cycles):
        post = sim.tick(inputs(cycle))
        want = expected(cycle, dict(post))
        for key, target in want.items():
            target_v = int(target) if isinstance(target, (bool, int)) else target
            got = post.get(key)
            if got != target_v:
                failures.append({"cycle": cycle, "output": key,
                                 "got": got, "want": target_v})
    return {"ok": not failures, "cycles": cycles,
            "failures": failures[:20], "total_failures": len(failures)}


__all__ = ["PIN_ORDERS", "components", "evaluate", "verify_combinational",
           "SequentialSim", "verify_sequential"]