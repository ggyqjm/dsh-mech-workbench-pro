#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Small teaching-grade time-domain verifier for RLC + 555 circuits.

The companion-model integrator is backward Euler at a fixed step.  It is
intended for *qualitative / first-order quantitative* checks that cannot be
expressed as a DC operating point:

* RC/RL charging and time constants;
* LC tank transient ringing and natural frequency;
* 555 astable oscillation (threshold crossing, output swing, period);
* 555 monostable quiescent state (trigger held inactive).

It is deliberately small and dependency-light (numpy only); it is not a
replacement for SPICE and does not model bipolar transistor parasitics.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence
import math

import numpy as np

from . import functional as F
from .nonlinear import _value, _is_ground, NonlinearSolveError

GROUND = {"0", "GND", "GNDA", "GNDD", "VSS", "DGND", "AGND", "地"}

RES_KINDS = {"R", "R_pot", "R_var", "R_nTC", "R_PTC"}
CAP_KINDS = {"C", "C_pol", "C_var"}
IND_KINDS = {"L", "L_core", "L_var"}
SRC_KINDS = {"V", "VAC", "VDC", "I", "IAC", "IDC"}


@dataclass
class TransientResult:
    time: np.ndarray
    traces: dict[str, np.ndarray]
    states: dict[str, list[bool]] = field(default_factory=dict)

    def final(self, net: str, default: float = 0.0) -> float:
        arr = self.traces.get(str(net))
        return float(arr[-1]) if arr is not None and len(arr) else default

    def at(self, net: str, idx: int, default: float = 0.0) -> float:
        arr = self.traces.get(str(net))
        if arr is None or not len(arr):
            return default
        return float(arr[max(0, min(len(arr) - 1, idx))])


class TransientSolver:
    """Backward-Euler MNA transient solver with a behavioural 555 model."""

    def __init__(self, netlist: Iterable[Mapping[str, Any]],
                 dt: float = 1e-6, tstop: float = 1e-3):
        self.raw = list(netlist)
        self.comps = F.components(self.raw)
        if dt <= 0 or tstop <= 0:
            raise NonlinearSolveError("transient dt/tstop must be positive")
        self.dt = float(dt)
        self.tstop = float(tstop)
        self.nodes: list[str] = []
        seen: set[str] = set()
        for c in self.comps:
            kind = c["kind"]
            if kind in ("IC",):
                pins = c.get("pins") or {}
                if not isinstance(pins, Mapping) or str((c.get("params") or {}).get("type") or "").lower() != "555":
                    raise NonlinearSolveError("unsupported IC in transient: %s" % kind)
                nets = list(pins.values())
            elif kind in RES_KINDS | CAP_KINDS | IND_KINDS | SRC_KINDS:
                nets = [c["pins"].get("1"), c["pins"].get("2")]
            else:
                # Ports and verification-only metadata are ignored.
                continue
            for net in nets:
                if net is None or _is_ground(net) or str(net) in seen:
                    continue
                seen.add(str(net))
                self.nodes.append(str(net))
        self.idx = {n: i for i, n in enumerate(self.nodes)}
        self.n = len(self.nodes)
        self.vsrc = [c for c in self.comps
                     if c["kind"] in ("V", "VAC", "VDC")]
        self.ind = [c for c in self.comps if c["kind"] in IND_KINDS]
        self.ics = [c for c in self.comps if c["kind"] == "IC"]
        self.branch_count = len(self.vsrc) + len(self.ind) + len(self.ics)
        self.size = self.n + self.branch_count
        if self.size == 0:
            raise NonlinearSolveError("empty transient network")

    def _v(self, x, net) -> float:
        if net is None or _is_ground(net):
            return 0.0
        i = self.idx.get(str(net))
        return float(x[i]) if i is not None else 0.0

    def _stamp_g(self, A, a, b, g: float) -> None:
        ia = self.idx.get(str(a)) if not _is_ground(a) else None
        ib = self.idx.get(str(b)) if not _is_ground(b) else None
        if ia is not None:
            A[ia, ia] += g
        if ib is not None:
            A[ib, ib] += g
        if ia is not None and ib is not None:
            A[ia, ib] -= g
            A[ib, ia] -= g

    def _stamp_rhs(self, rhs, a, b, cur: float) -> None:
        ia = self.idx.get(str(a)) if not _is_ground(a) else None
        ib = self.idx.get(str(b)) if not _is_ground(b) else None
        if ia is not None:
            rhs[ia] -= cur
        if ib is not None:
            rhs[ib] += cur

    def _solve_step(self, prev: np.ndarray, prev_i: np.ndarray,
                    ic_state: list[bool], t: float) -> tuple[np.ndarray, np.ndarray]:
        h = self.dt
        A = np.zeros((self.size, self.size), dtype=float)
        rhs = np.zeros(self.size, dtype=float)
        # tiny gmin for floating nodes
        for k in range(self.n):
            A[k, k] += 1e-12
        # resistors
        for c in self.comps:
            if c["kind"] in RES_KINDS:
                a, b = c["pins"].get("1"), c["pins"].get("2")
                val = _value(c)
                if val <= 0:
                    val = 1e12
                self._stamp_g(A, a, b, 1.0 / val)
        # capacitors, backward Euler companion
        for c in self.comps:
            if c["kind"] in CAP_KINDS:
                a, b = c["pins"].get("1"), c["pins"].get("2")
                val = _value(c)
                if val < 0:
                    raise NonlinearSolveError("negative capacitor in %s" % c["ref"])
                g = val / h
                self._stamp_g(A, a, b, g)
                vprev = self._v(prev, a) - self._v(prev, b)
                self._stamp_rhs(rhs, a, b, -g * vprev)  # i_eq = -g*vprev
        # independent current sources
        for c in self.comps:
            if c["kind"] in ("I", "IAC", "IDC"):
                a, b = c["pins"].get("1"), c["pins"].get("2")
                self._stamp_rhs(rhs, a, b, -_value(c))  # current a->b leaves a
        # independent voltage sources
        for k, c in enumerate(self.vsrc):
            a, b = c["pins"].get("1"), c["pins"].get("2")
            row = self.n + k
            ia = self.idx.get(str(a)) if not _is_ground(a) else None
            ib = self.idx.get(str(b)) if not _is_ground(b) else None
            if ia is not None:
                A[ia, row] += 1.0
                A[row, ia] += 1.0
            if ib is not None:
                A[ib, row] -= 1.0
                A[row, ib] -= 1.0
            rhs[row] = _value(c)
        # inductors: backward Euler companion branch
        base = self.n + len(self.vsrc)
        for k, c in enumerate(self.ind):
            a, b = c["pins"].get("1"), c["pins"].get("2")
            val = _value(c)
            if val <= 0:
                val = 1e-9
            rl = val / h
            row = base + k
            ia = self.idx.get(str(a)) if not _is_ground(a) else None
            ib = self.idx.get(str(b)) if not _is_ground(b) else None
            if ia is not None:
                A[ia, row] += 1.0
                A[row, ia] += 1.0
            if ib is not None:
                A[ib, row] -= 1.0
                A[row, ib] -= 1.0
            A[row, row] -= rl
            rhs[row] = -rl * float(prev_i[k])
        # behavioural 555 blocks
        base += len(self.ind)
        for k, c in enumerate(self.ics):
            pins = c.get("pins") or {}
            vcc = pins.get("vcc")
            gnd = pins.get("gnd", "0")
            out = pins.get("out")
            dis = pins.get("dis")
            row = base + k
            if out is not None and not _is_ground(out):
                io = self.idx.get(str(out))
                A[io, row] += 1.0
                A[row, io] += 1.0
                # derive VCC from the forcing source if available
                vcc_val = 0.0
                for vs in self.vsrc:
                    va, vb = vs["pins"].get("1"), vs["pins"].get("2")
                    if (str(va) == str(vcc) and _is_ground(vb)) or \
                       (str(vb) == str(vcc) and _is_ground(va)):
                        vcc_val = abs(_value(vs))
                        break
                if vcc_val <= 0.0:
                    vcc_val = max(0.0, self._v(prev, vcc) - self._v(prev, gnd))
                high = bool(ic_state[k])
                rhs[row] = (vcc_val * 0.98 if high else 0.02)
            if dis is not None and not _is_ground(dis):
                # discharge transistor ON when output is low
                gdis = 1e-9 if bool(ic_state[k]) else 1.0 / 25.0
                if not _is_ground(gnd):
                    self._stamp_g(A, dis, gnd, gdis)
                else:
                    idn = self.idx.get(str(dis))
                    if idn is not None:
                        A[idn, idn] += gdis
        try:
            x = np.linalg.solve(A, rhs)
        except Exception as exc:
            raise NonlinearSolveError("transient MNA solve failed: %s" % exc) from exc
        cur_i = np.array([float(x[self.n + len(self.vsrc) + k])
                          for k in range(len(self.ind))], dtype=float)
        return x, cur_i

    def solve(self) -> TransientResult:
        h = self.dt
        steps = max(1, int(math.ceil(self.tstop / h)))
        # Start from zero state, with forcing sources already at t=0+ values
        # on their positive nodes (needed so an inactive trigger reads high in
        # a 555 monostable before the first solve).
        prev = np.zeros(self.n, dtype=float)
        for vs in self.vsrc:
            a, b = vs["pins"].get("1"), vs["pins"].get("2")
            if _is_ground(b) and not _is_ground(a) and str(a) in self.idx:
                prev[self.idx[str(a)]] = _value(vs)
        prev_i = np.zeros(len(self.ind), dtype=float)
        ic_state: list[bool] = [False for _ in self.ics]
        traces = {n: np.zeros(steps + 1, dtype=float) for n in self.nodes}
        states = {str(c["ref"]): [False] * (steps + 1) for c in self.ics}
        times = np.zeros(steps + 1, dtype=float)
        for i in range(self.n):
            traces[self.nodes[i]][0] = float(prev[i])
        for step in range(1, steps + 1):
            t = step * h
            # update 555 latch from the previous solution (thresholds 1/3,
            # 2/3 VCC; trigger low sets output high, threshold high resets).
            for k, c in enumerate(self.ics):
                pins = c.get("pins") or {}
                vcc = pins.get("vcc")
                gnd = pins.get("gnd", "0")
                vcc_val = max(0.0, self._v(prev, vcc) - self._v(prev, gnd))
                # nominal source may not have propagated to a non-ground pin
                if vcc_val < 0.5:
                    for vs in self.vsrc:
                        va, vb = vs["pins"].get("1"), vs["pins"].get("2")
                        if (str(va) == str(vcc) and _is_ground(vb)) or \
                           (str(vb) == str(vcc) and _is_ground(va)):
                            vcc_val = abs(_value(vs))
                            break
                v_trg = self._v(prev, pins.get("trg"))
                v_thr = self._v(prev, pins.get("thr"))
                v_rst = self._v(prev, pins.get("rst"))
                s = ic_state[k]
                if pins.get("rst") is not None and v_rst < 0.6:
                    s = False
                elif v_trg < vcc_val / 3.0:
                    s = True
                elif v_thr > 2.0 * vcc_val / 3.0:
                    s = False
                ic_state[k] = s
            x, cur_i = self._solve_step(prev, prev_i, ic_state, t)
            for i, n in enumerate(self.nodes):
                traces[n][step] = float(x[i])
            for k, c in enumerate(self.ics):
                states[str(c["ref"])][step] = bool(ic_state[k])
            times[step] = t
            prev = x[: self.n]
            prev_i = cur_i
        return TransientResult(time=times, traces=traces, states=states)


def solve_transient(netlist: Iterable[Mapping[str, Any]],
                    dt: float = 1e-6, tstop: float = 1e-3) -> TransientResult:
    return TransientSolver(netlist, dt=dt, tstop=tstop).solve()


__all__ = ["TransientSolver", "TransientResult", "solve_transient"]