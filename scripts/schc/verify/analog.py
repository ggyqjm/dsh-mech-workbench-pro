#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Linear analog verification kernel (ANA-*): DC operating point + AC MNA.

The solver is intentionally small and dependency-light (only numpy for the
linear solve).  It works directly on the raw netlist so it is independent from
the placement/routing engine.

Supported elements
------------------
R, C, L, V/VAC, I, E (VCVS), G (VCCS), ideal op-amp U.

DC analysis: capacitors open, inductors short (0 V branch), V sources at their
DC value (VAC = 0 small-signal), I sources at DC value, C/L open/short.
AC analysis: V sources become AC zero (or 1 V if ``VAC``), capacitors and
inductors use their complex admittance at ``s=j*2*pi*f``; op-amps are ideal
nullors (V+ = V-, output current free).

These checks are meant for small-signal linear textbook circuits; nonlinear
transistor/diode large-signal circuits are intentionally rejected
(``NonlinearCircuit``) so callers cannot mistake this for a SPICE engine.
"""
from __future__ import annotations

import cmath
import math
from typing import Any, Iterable, Mapping

from .electrical import parse_value
from .functional import components

try:  # numpy is optional at import time; solve() gives a clear error.
    import numpy as _np
except Exception:  # pragma: no cover
    _np = None

_GROUND = {"0", "gnd", "ground", "agnd", "dgnd", "vss", "vee", "地"}
_NONLINEAR = {"D", "D_zener", "D_led", "D_schottky", "D_tvs", "D_var",
              "D_photo", "Q_npn", "Q_pnp", "Q_photo", "M_nmos", "M_pmos",
              "M_nmos_d", "M_pmos_d", "J_njfet", "J_pjfet", "IGBT", "SCR",
              "TRIAC", "DIAC", "IC", "MIXER", "FILTER", "DAC", "ADC", "PLL",
              "MEM", "OTA", "VCO", "OSCILLATOR", "AGC", "VGA", "LOGAMP",
              "PEAK_DET", "LEVEL_SHIFTER", "MULT", "Block", "BUS_XCVR"}


class NonlinearCircuit(ValueError):
    """Raised when a netlist contains elements outside linear small-signal MNA."""


class AnalogSolveError(RuntimeError):
    """Raised when MNA matrix is singular (floating net / missing DC path)."""


def _is_ground(name: Any) -> bool:
    return str(name).strip().lower() in _GROUND


def _val(comp: dict[str, Any], key: str = "value", default: float = 0.0) -> float:
    raw = comp["params"].get(key)
    if raw is None:
        raw = comp["item"].get(key)
    if raw is None:
        raw = comp["item"].get("value")
    v = parse_value(raw)
    return default if v is None else v


class LinearCircuit:
    """MNA model of a small-signal linear netlist."""

    def __init__(self, netlist: Iterable[Mapping[str, Any]]):
        self.netlist = list(netlist)
        self.comps = components(self.netlist)
        self.nets: list[str] = []
        self._index: dict[str, int] = {}
        self._collect_nodes()
        self._branches: list[dict[str, Any]] = []
        self._check_supported()

    def _collect_nodes(self) -> None:
        seen: set[str] = set()
        for comp in self.comps:
            for net in comp["pins"].values():
                if _is_ground(net) or net in seen:
                    continue
                seen.add(net)
                self.nets.append(net)
        for i, net in enumerate(self.nets):
            self._index[net] = i

    def _check_supported(self) -> None:
        bad = sorted({c["kind"] for c in self.comps if c["kind"] in _NONLINEAR})
        if bad:
            raise NonlinearCircuit("nonlinear/block elements: " + ", ".join(bad))
        allowed = {"R", "R_pot", "R_var", "C", "C_pol", "C_var", "L", "L_core",
                   "L_var", "V", "VAC", "VDC", "I", "IAC", "IDC", "E", "G",
                   "U", "OPAMP"}
        unknown = sorted({c["kind"] for c in self.comps if c["kind"] not in allowed})
        if unknown:
            raise NonlinearCircuit("unsupported elements: " + ", ".join(unknown))

    def _node(self, net: str | None) -> int | None:
        if net is None or _is_ground(net):
            return None
        return self._index.get(str(net))

    def _matrix_size(self, ac: bool = False) -> tuple[int, int, list[dict[str, Any]]]:
        """Return (n_nodes, n_branches, branch_specs)."""
        branches: list[dict[str, Any]] = []
        for comp in self.comps:
            kind = comp["kind"]
            p = comp["pins"]
            if kind in ("V", "VAC", "VDC"):
                branches.append({"comp": comp, "type": "V",
                                 "a": p.get("1"), "b": p.get("2"),
                                 "dc": _val(comp) if kind != "VAC" else 0.0,
                                 "ac": 1.0 if kind == "VAC" else 0.0})
            elif kind in ("I", "IAC", "IDC"):
                # current source no branch unknown; stamped directly in RHS
                pass
            elif kind == "L" or kind in ("L_core", "L_var"):
                # DC: inductor is a 0 V branch; AC: stamped as admittance above.
                if not ac:
                    branches.append({"comp": comp, "type": "L",
                                     "a": p.get("1"), "b": p.get("2")})
            elif kind in ("E",):
                branches.append({"comp": comp, "type": "E",
                                 "out1": p.get("out1"), "out2": p.get("out2"),
                                 "ctrl1": p.get("ctrl1"), "ctrl2": p.get("ctrl2"),
                                 "gain": _val(comp, "gain", _val(comp, "value", 1.0))})
            elif kind in ("G",):
                pass
            elif kind in ("U", "OPAMP"):
                branches.append({"comp": comp, "type": "U",
                                 "inp": p.get("in2"), "inn": p.get("in1"),
                                 "out": p.get("out")})
        return len(self.nets), len(branches), branches

    def solve(self, freq: float | None = None, drive_net: str | None = None) -> dict[str, Any]:
        """Solve at DC (freq=None) or AC small-signal at ``freq`` Hz."""
        if _np is None:  # pragma: no cover
            raise AnalogSolveError("numpy is required for MNA analysis")
        ac = freq is not None
        n, nb, branches = self._matrix_size(ac=ac)
        if n == 0:
            raise AnalogSolveError("no non-ground nodes")
        size = n + nb
        A = _np.zeros((size, size), dtype=complex if ac else float)
        z = _np.zeros(size, dtype=complex if ac else float)
        gmin = 1e-12
        # tiny shunt conductance keeps otherwise floating nodes solvable; it is
        # also a numerical sanity check: a real floating node produces ~0 V
        # but a truly singular matrix still gets caught by condition checks.
        if not ac:
            for i in range(n):
                A[i, i] += gmin

        def stamp(a, b, y):
            ia, ib = self._node(a), self._node(b)
            if ia is not None:
                A[ia, ia] += y
            if ib is not None:
                A[ib, ib] += y
            if ia is not None and ib is not None:
                A[ia, ib] -= y
                A[ib, ia] -= y

        def stamp_rhs(net, value):
            i = self._node(net)
            if i is not None:
                z[i] += value

        s = 2j * math.pi * float(freq) if ac else 0.0
        for comp in self.comps:
            kind, p = comp["kind"], comp["pins"]
            if kind in ("R", "R_pot", "R_var"):
                r = _val(comp)
                if r <= 0:
                    raise AnalogSolveError("resistor %s has non-positive value" % comp["ref"])
                stamp(p.get("1"), p.get("2"), 1.0 / r)
            elif kind in ("C", "C_pol", "C_var"):
                if ac:
                    c = _val(comp)
                    if c <= 0:
                        raise AnalogSolveError("capacitor %s has non-positive value" % comp["ref"])
                    stamp(p.get("1"), p.get("2"), s * c)
            elif kind in ("L", "L_core", "L_var"):
                if ac:
                    l = _val(comp)
                    if l <= 0:
                        raise AnalogSolveError("inductor %s has non-positive value" % comp["ref"])
                    stamp(p.get("1"), p.get("2"), 1.0 / (s * l))
            elif kind in ("I", "IAC", "IDC"):
                val = _val(comp) if kind != "IAC" else 1.0
                if ac and kind != "IAC":
                    val = 0.0
                a, b = self._node(p.get("1")), self._node(p.get("2"))
                if a is not None:
                    z[a] -= val
                if b is not None:
                    z[b] += val
            elif kind == "G":
                # VCCS: item uses nodes [out+, out-] and ctrl=[c+, c-]
                gm = _val(comp, "gm", _val(comp, "gain", 1.0))
                out_a, out_b = p.get("1"), p.get("2")
                ctrl = comp["item"].get("vctrl") or comp["params"].get("vctrl")
                if isinstance(ctrl, (list, tuple)) and len(ctrl) == 2:
                    c1, c2 = str(ctrl[0]), str(ctrl[1])
                    ia, ib = self._node(out_a), self._node(out_b)
                    i1, i2 = self._node(c1), self._node(c2)
                    for row, sign in ((ia, 1.0), (ib, -1.0)):
                        if row is not None:
                            if i1 is not None:
                                A[row, i1] += sign * gm
                            if i2 is not None:
                                A[row, i2] -= sign * gm

        # branch rows/cols for V sources, inductors, E, ideal op-amps
        for j, br in enumerate(branches):
            col = n + j
            typ = br["type"]
            if typ in ("V", "L"):
                a, b = self._node(br["a"]), self._node(br["b"])
                if a is not None:
                    A[a, col] += 1.0
                    A[col, a] += 1.0
                if b is not None:
                    A[b, col] -= 1.0
                    A[col, b] -= 1.0
                if typ == "V":
                    if ac:
                        if drive_net is not None and br["a"] == drive_net:
                            z[col] = 1.0
                        elif drive_net is not None and br["b"] == drive_net:
                            z[col] = -1.0
                        else:
                            z[col] = 0.0 if br["ac"] == 0 else br["ac"]
                    else:
                        z[col] = br["dc"]
                else:
                    z[col] = 0.0
            elif typ == "E":
                # V(out1)-V(out2) = gain*(V(ctrl1)-V(ctrl2))
                o1, o2 = self._node(br["out1"]), self._node(br["out2"])
                c1, c2 = self._node(br["ctrl1"]), self._node(br["ctrl2"])
                if o1 is not None:
                    A[o1, col] += 1.0
                    A[col, o1] += 1.0
                if o2 is not None:
                    A[o2, col] -= 1.0
                    A[col, o2] -= 1.0
                if c1 is not None:
                    A[col, c1] -= br["gain"]
                if c2 is not None:
                    A[col, c2] += br["gain"]
            elif typ == "U":
                ip, inn, out = self._node(br["inp"]), self._node(br["inn"]), self._node(br["out"])
                # constraint V(+) - V(-) = 0 and output current into branch
                if ip is not None:
                    A[col, ip] += 1.0
                if inn is not None:
                    A[col, inn] -= 1.0
                if out is not None:
                    A[out, col] += 1.0
                    # nullor constraint row must NOT contain V(out)

        # Solve; report singularity explicitly.
        try:
            cond = _np.linalg.cond(A)
            if not _np.isfinite(cond) or cond > 1e14:
                raise AnalogSolveError("singular/stiff MNA matrix (cond=%g)" % cond)
            x = _np.linalg.solve(A, z)
        except AnalogSolveError:
            raise
        except Exception as exc:
            raise AnalogSolveError("MNA solve failed: %s" % exc) from exc
        nodes = {"0": 0.0 + 0.0j if ac else 0.0}
        for net, idx in self._index.items():
            nodes[net] = x[idx]
        branches_out = []
        for j, br in enumerate(branches):
            branches_out.append({"ref": br["comp"]["ref"], "type": br["type"],
                                 "value": x[n + j]})
        return {"nodes": nodes, "branches": branches_out,
                "freq": freq, "ac": ac}


def trans_ratio(circuit: LinearCircuit, out_net: str, in_net: str,
                freq: float | None = None) -> complex:
    """Return V(out)/V(in) for a solved circuit (DC float or AC complex)."""
    res = circuit.solve(freq, drive_net=(in_net if freq is not None else None))
    nodes = res["nodes"]
    if in_net not in nodes or out_net not in nodes:
        raise AnalogSolveError("missing node %r or %r" % (out_net, in_net))
    den = nodes[in_net]
    if abs(den) < 1e-15:
        raise AnalogSolveError("input node %r is zero" % in_net)
    return nodes[out_net] / den


__all__ = ["LinearCircuit", "NonlinearCircuit", "AnalogSolveError",
           "trans_ratio"]