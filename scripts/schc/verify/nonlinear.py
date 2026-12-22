#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Small-signal-free DC operating-point solver for diode/BJT/MOS circuits.

This is a compact teaching-grade nonlinear DC solver (compact device models +
Newton-Raphson with a finite-difference Jacobian).  It is deliberately
independent from rendering and is used to verify bias points, rail headroom,
clamp levels and current-mirror transfer for nonlinear device families.
It is not a replacement for a full SPICE transient/AC simulator.
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Any, Iterable, Mapping
import math

try:
    import numpy as np  # type: ignore
except Exception:  # pragma: no cover
    np = None  # type: ignore

from . import functional as F

VT = 0.025852
IS = 1e-14
BETA_F = 100.0
BETA_R = 1.0
ALPHA_F = BETA_F / (BETA_F + 1.0)
ALPHA_R = BETA_R / (BETA_R + 1.0)
DIODE_IS = 1e-12
ZENER_VZ = 5.0
MOS_VTH = 1.0
MOS_K = 2.0e-3
MOS_LAMBDA = 0.02
JFET_IDSS = 10.0e-3
JFET_VP = -2.0
JFET_LAMBDA = 0.01
G_MIN = 1e-12
GROUND = {"0", "GND", "GNDA", "GNDD", "VSS", "DGND", "AGND", "地"}


class NonlinearSolveError(RuntimeError):
    pass


def _is_ground(net: str | None) -> bool:
    return net is None or str(net).strip().upper() in GROUND or str(net).strip().upper().startswith("GND")


def _exp(v: float) -> float:
    x = max(-40.0, min(40.0, float(v)))
    return math.exp(x)


def diode_i(vd: float, zener: bool = False, vz: float = ZENER_VZ) -> float:
    i = DIODE_IS * (_exp(vd / VT) - 1.0)
    if zener:
        # smooth reverse breakdown knee + 10 ohm dynamic resistance
        x = -(vd + vz) / 0.02
        if x > 40.0:
            vov = -(vd + vz)
        elif x < -40.0:
            vov = 0.0
        else:
            vov = 0.02 * math.log1p(math.exp(x))
        i -= vov / 10.0
    return i


def diode_g(vd: float, zener: bool = False, vz: float = ZENER_VZ) -> float:
    g = DIODE_IS / VT * _exp(vd / VT)
    if zener:
        x = -(vd + vz) / 0.02
        if -40.0 < x < 40.0:
            g += (1.0 / (1.0 + math.exp(-x))) / 10.0
        elif x >= 40.0:
            g += 1.0 / 10.0
    return g


def bjt_currents(vbe: float, vbc: float) -> tuple[float, float, float]:
    """Return (Ic, Ib, Ie) entering the device for an NPN Ebers-Moll model."""
    If = IS * (_exp(vbe / VT) - 1.0)
    Ir = IS * (_exp(vbc / VT) - 1.0)
    Ic = ALPHA_F * If - Ir
    Ib = (1.0 - ALPHA_F) * If + (1.0 - ALPHA_R) * Ir
    Ie = -If + ALPHA_R * Ir
    return Ic, Ib, Ie


def mos_id(vgs: float, vds: float, vth: float = MOS_VTH,
           k: float = MOS_K, lam: float = MOS_LAMBDA) -> float:
    """NMOS drain-to-source current (symmetric around vds=0)."""
    if vds < 0:
        return -mos_id(vgs - vds, -vds, vth, k, lam)
    vov = vgs - vth
    if vov <= 0:
        return 0.0
    if vds < vov:
        return k * (vov * vds - 0.5 * vds * vds) * (1.0 + lam * vds)
    return 0.5 * k * vov * vov * (1.0 + lam * vds)



def jfet_id(vgs: float, vds: float, idss: float = JFET_IDSS,
            vp: float = JFET_VP, lam: float = JFET_LAMBDA) -> float:
    """Shichman-Hodges JFET current for an n-channel device (symmetric)."""
    if vds < 0:
        return -jfet_id(vgs - vds, -vds, idss, vp, lam)
    vov = vgs - vp
    if vov <= 0:
        return 0.0
    beta = idss / (vp * vp) if abs(vp) > 1e-12 else idss
    if vds < vov:
        return beta * (2.0 * vov * vds - vds * vds) * (1.0 + lam * vds)
    return beta * vov * vov * (1.0 + lam * vds)


def _value(comp: Mapping[str, Any]) -> float:
    raw = comp["params"].get("value", comp.get("item", {}).get("value"))
    if raw is None:
        return 0.0
    if isinstance(raw, (int, float)):
        return float(raw)
    text = str(raw).strip()
    suffixes = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "m": 1e-3,
                "k": 1e3, "K": 1e3, "M": 1e6, "G": 1e9}
    if text and text[-1] in suffixes:
        try:
            return float(text[:-1]) * suffixes[text[-1]]
        except ValueError:
            pass
    # strip trailing unit letters
    import re
    m = re.match(r"^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)([a-zA-Zµ]*)", text)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2)
    mult = 1.0
    if unit:
        if unit[0] in suffixes:
            mult = suffixes[unit[0]]
    return val * mult


@dataclass
class DCSolution:
    nodes: dict[str, float]
    branches: dict[str, float]
    iterations: int
    residual: float
    converged: bool


class DCSolver:
    """Newton-Raphson DC solver for R/V/I/D/Q/M networks (C open, L short)."""

    def __init__(self, netlist: Iterable[Mapping[str, Any]]):
        if np is None:  # pragma: no cover
            raise NonlinearSolveError("numpy is required for nonlinear DC analysis")
        self.raw = list(netlist)
        self.comps = F.components(self.raw)
        self.nodes: list[str] = []
        seen: set[str] = set()
        for c in self.comps:
            if c["kind"] not in ("R", "R_pot", "R_var", "R_nTC", "R_PTC",
                                 "C", "C_pol", "C_var", "L", "L_core", "L_var",
                                 "V", "VAC", "VDC", "I", "IAC", "IDC",
                                 "D", "D_zener", "D_led", "D_schottky", "D_tvs",
                                 "Q_npn", "Q_pnp", "M_nmos", "M_pmos",
                                 "J_njfet", "J_pjfet", "J_nfet", "J_pfet", "J"):
                continue
            # unknown block is left to the linear/analog verifier
        for c in self.comps:
            if c["kind"] in ("C", "C_pol", "C_var"):
                continue
            for net in c["pins"].values():
                if _is_ground(net) or net in seen:
                    continue
                seen.add(net)
                self.nodes.append(str(net))
        self.idx = {n: i for i, n in enumerate(self.nodes)}
        self.vsrc = [c for c in self.comps
                     if c["kind"] in ("V", "VAC", "VDC")]
        self.n = len(self.nodes)
        self.m = len(self.vsrc)
        self.size = self.n + self.m

    def _v(self, x, net: str | None) -> float:
        if _is_ground(net):
            return 0.0
        i = self.idx.get(str(net))
        return float(x[i]) if i is not None else 0.0

    def _add_current(self, res, net: str | None, cur: float) -> None:
        if _is_ground(net):
            return
        i = self.idx.get(str(net))
        if i is not None:
            res[i] += cur

    def residual(self, x) -> "np.ndarray":
        res = np.zeros(self.size, dtype=float)
        # tiny gmin to ground stabilises floating nodes
        for i in range(self.n):
            res[i] += G_MIN * x[i]
        bi = 0
        for c in self.comps:
            kind = c["kind"]
            p = c["pins"]
            if kind in ("C", "C_pol", "C_var"):
                continue
            if kind in ("R", "R_pot", "R_var", "R_nTC", "R_PTC"):
                a, b = p.get("1"), p.get("2")
                val = _value(c)
                if val <= 0:
                    val = 1e12
                cur = (self._v(x, a) - self._v(x, b)) / val
                self._add_current(res, a, cur)
                self._add_current(res, b, -cur)
            elif kind in ("V", "VAC", "VDC"):
                a, b = p.get("1"), p.get("2")
                cur = float(x[self.n + bi]) if bi < self.m else 0.0
                self._add_current(res, a, cur)
                self._add_current(res, b, -cur)
                res[self.n + bi] += self._v(x, a) - self._v(x, b) - _value(c)
                bi += 1
            elif kind in ("L", "L_core", "L_var"):
                a, b = p.get("1"), p.get("2")
                # DC short: approximate with 1 mOhm
                cur = (self._v(x, a) - self._v(x, b)) / 1e-3
                self._add_current(res, a, cur)
                self._add_current(res, b, -cur)
            elif kind in ("I", "IAC", "IDC"):
                a, b = p.get("1"), p.get("2")
                cur = _value(c)
                self._add_current(res, a, cur)
                self._add_current(res, b, -cur)
            elif kind in ("D", "D_zener", "D_led", "D_schottky", "D_tvs"):
                a, b = p.get("1"), p.get("2")
                vd = self._v(x, a) - self._v(x, b)
                vz = _value(c)
                cur = diode_i(vd, kind == "D_zener", vz if vz > 0 else ZENER_VZ)
                self._add_current(res, a, cur)
                self._add_current(res, b, -cur)
            elif kind in ("Q_npn", "Q_pnp"):
                cc, bb, ee = p.get("C"), p.get("B"), p.get("E")
                if kind == "Q_npn":
                    vbe = self._v(x, bb) - self._v(x, ee)
                    vbc = self._v(x, bb) - self._v(x, cc)
                    ic, ib, ie = bjt_currents(vbe, vbc)
                    self._add_current(res, cc, ic)
                    self._add_current(res, bb, ib)
                    self._add_current(res, ee, ie)
                else:
                    veb = self._v(x, ee) - self._v(x, bb)
                    vcb = self._v(x, cc) - self._v(x, bb)
                    ic, ib, ie = bjt_currents(veb, vcb)
                    # PNP terminal currents are reversed in direction
                    self._add_current(res, cc, -ic)
                    self._add_current(res, bb, -ib)
                    self._add_current(res, ee, -ie)
            elif kind in ("M_nmos", "M_pmos"):
                dd, gg, ss = p.get("D"), p.get("G"), p.get("S")
                if kind == "M_nmos":
                    vgs = self._v(x, gg) - self._v(x, ss)
                    vds = self._v(x, dd) - self._v(x, ss)
                    cur = mos_id(vgs, vds)
                    self._add_current(res, dd, cur)
                    self._add_current(res, ss, -cur)
                else:
                    vsg = self._v(x, ss) - self._v(x, gg)
                    vsd = self._v(x, ss) - self._v(x, dd)
                    cur = mos_id(vsg, vsd)  # source -> drain current
                    self._add_current(res, ss, cur)
                    self._add_current(res, dd, -cur)
            elif kind in ("J_njfet", "J_pjfet", "J_nfet", "J_pfet", "J"):
                dd, gg, ss = p.get("D"), p.get("G"), p.get("S")
                is_p = kind in ("J_pjfet", "J_pfet") or str(
                    c.get("item", {}).get("polarity") or "").lower().startswith("p")
                if not is_p:
                    vgs = self._v(x, gg) - self._v(x, ss)
                    vds = self._v(x, dd) - self._v(x, ss)
                    cur = jfet_id(vgs, vds)
                    self._add_current(res, dd, cur)
                    self._add_current(res, ss, -cur)
                else:
                    vsg = self._v(x, ss) - self._v(x, gg)
                    vsd = self._v(x, ss) - self._v(x, dd)
                    # p-JFET is the complement: turn on when vsg > |VP|
                    cur = jfet_id(vsg, vsd, idss=JFET_IDSS, vp=-JFET_VP,
                                  lam=JFET_LAMBDA)
                    self._add_current(res, ss, cur)
                    self._add_current(res, dd, -cur)
            else:
                raise NonlinearSolveError("unsupported DC element %s (%s)" % (c["ref"], kind))
        return res

    def _jac(self, x):
        f0 = self.residual(x)
        J = np.zeros((self.size, self.size), dtype=float)
        for j in range(self.size):
            h = 1e-6 * max(1.0, abs(float(x[j])))
            xp = x.copy()
            xp[j] += h
            J[:, j] = (self.residual(xp) - f0) / h
        return J, f0

    def solve(self, max_iter: int = 80) -> DCSolution:
        if self.size == 0:
            raise NonlinearSolveError("empty DC network")
        x = np.zeros(self.size, dtype=float)
        # seed voltage sources at nominal value to help Newton start
        bi = 0
        for c in self.comps:
            if c["kind"] in ("V", "VAC", "VDC"):
                a = self.idx.get(str(c["pins"].get("1")))
                if a is not None and _is_ground(c["pins"].get("2")):
                    x[a] = _value(c)
                bi += 1
        last = float("inf")
        for it in range(max_iter):
            J = None
            try:
                J, f = self._jac(x)
                # regularise nearly singular Jacobian
                J = J + np.eye(self.size) * 1e-12
                dx = np.linalg.solve(J, -f)
            except Exception as exc:
                if J is None:
                    raise NonlinearSolveError("DC Jacobian failed: %s" % exc) from exc
                dx = np.linalg.lstsq(J, -f, rcond=None)[0]
            norm = float(np.max(np.abs(f))) if f.size else 0.0
            if norm < 1e-8:
                break
            # damping: keep exponential devices in range and reduce residual
            step = 1.0
            accepted = False
            for _ in range(18):
                xn = x + step * dx
                # limit junction voltage swings to avoid overflow overshoot
                step_norm = float(np.max(np.abs(step * dx))) if dx.size else 0.0
                try:
                    fn = self.residual(xn)
                    nn = float(np.max(np.abs(fn))) if fn.size else 0.0
                except Exception:
                    nn = float("inf")
                if nn < norm or nn < 1e-8:
                    x = xn
                    accepted = True
                    break
                step *= 0.5
            if not accepted:
                x = x + 0.1 * dx
            last = norm
        f = self.residual(x)
        norm = float(np.max(np.abs(f))) if f.size else 0.0
        ok = norm < 1e-5
        if not ok:
            raise NonlinearSolveError("DC Newton did not converge (residual %.3g)" % norm)
        nodes = {n: float(x[i]) for n, i in self.idx.items()}
        nodes["0"] = 0.0
        br = {}
        for k, c in enumerate(self.vsrc):
            br[c["ref"]] = float(x[self.n + k])
        return DCSolution(nodes=nodes, branches=br, iterations=it + 1,
                          residual=norm, converged=ok)


def solve_dc(netlist: Iterable[Mapping[str, Any]]) -> DCSolution:
    return DCSolver(netlist).solve()


__all__ = ["DCSolver", "DCSolution", "NonlinearSolveError", "solve_dc", "diode_i", "bjt_currents", "mos_id", "jfet_id"]