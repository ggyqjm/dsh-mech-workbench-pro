#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""解题层电学规则（v1.10.0 T9 / D15）：抓"算错"，不只抓"连错"。

定位（用户 2026-11-20 裁定）：
  模拟 ERC（R1–R6）回答"网表连得像不像电路"；E1–E7 回答"图是不是这个门"。
  它们都回答不了"这道题**算得对吗**"。本模块补五类**对着答案**的规则：

  bias-state          工作区判错（该放大算成饱和）→ blocker
  answer-consistency  图上数字 ≠ 卡上数字 ≠ 求解数字 → blocker
  unit-magnitude      量纲/量级错（mm 当 m、MPa 当 Pa）→ error
  undetermined        条件不足却给了"看着对"的数 → blocker（不许降 warning）
  cross-method        单路算错无法自证（两路解不一致）→ warning

契约（spec["reasoning"]，全部可选；缺省 = 不跑、不报）：
  {
    "answers": {"VB": {"value": 2.05, "unit": "V", "quantity": "voltage"},
                "ICQ": {"value": 1.2, "unit": "mA", "quantity": "current"}},
    "region":  {"Q1": "active"},                       # 卡片/题解声明
    "kernel":  {"Q1": {"region": "active", "vce": 4.9, "vce_sat": 0.3}},
    "mna":     {"ground": "0", "elements": [...]},     # ee_analyze op=mna 输入
    "methods": [{"name": "analytic", "values": {"Av": -120.5}},
                {"name": "numeric",  "values": {"Av": -120.5}}],
    "determinate": false,
    "missing": ["Ib（基极电流）", "RE 的取值"],
    "unknowns": 5, "equations": 3,
    "formulas": {"VB": "VB = VCC·R2/(R1+R2)"}
  }

红线：
  * 不改题目的正确数值来让规则变绿；
  * undetermined 永远 blocker，不允许降级；
  * 每条 finding 必须给"哪个量、期望多少、实际多少"，不许只说"不一致"。
"""

import math

RULES = ("bias-state", "answer-consistency", "unit-magnitude",
         "undetermined", "cross-method")

REL_TOL = 1e-9

# 12 类物理量：单位 → SI 因子
UNIT_FACTORS = {
    "length": {"m": 1.0, "cm": 1e-2, "mm": 1e-3, "um": 1e-6, "µm": 1e-6,
               "nm": 1e-9, "km": 1e3},
    "force": {"N": 1.0, "kN": 1e3, "MN": 1e6, "mN": 1e-3},
    "stress": {"Pa": 1.0, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9},
    "voltage": {"V": 1.0, "mV": 1e-3, "kV": 1e3, "uV": 1e-6, "µV": 1e-6},
    "current": {"A": 1.0, "mA": 1e-3, "uA": 1e-6, "µA": 1e-6, "nA": 1e-9},
    "resistance": {"Ω": 1.0, "ohm": 1.0, "kΩ": 1e3, "MΩ": 1e6,
                   "k": 1e3, "M": 1e6},
    "capacitance": {"F": 1.0, "mF": 1e-3, "uF": 1e-6, "µF": 1e-6,
                    "nF": 1e-9, "pF": 1e-12},
    "inductance": {"H": 1.0, "mH": 1e-3, "uH": 1e-6, "µH": 1e-6},
    "frequency": {"Hz": 1.0, "kHz": 1e3, "MHz": 1e6, "GHz": 1e9},
    "time": {"s": 1.0, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "ns": 1e-9},
    "temperature": {"K": 1.0, "C": 1.0, "°C": 1.0},
    "gain": {"dB": 1.0, "": 1.0, "倍": 1.0},
}

# 合理量程（SI）。越界 = "单位或量级给错了"，不是"数值不精确"。
RANGES = {
    "length": (1e-9, 1e5), "force": (1e-3, 1e10), "stress": (1.0, 1e13),
    "voltage": (1e-6, 1e7), "current": (1e-9, 1e5),
    "resistance": (1e-3, 1e13), "capacitance": (1e-15, 10.0),
    "inductance": (1e-12, 1e2), "frequency": (1e-3, 1e12),
    # 增益"倍"可以到 1e5（多级放大）；dB 的 ±400 不在同一档，量级判据
    # 只防"把 dB 当倍数/把倍数当 dB"这种量级错
    "time": (1e-12, 1e7), "temperature": (0.1, 1e5),
    "gain": (-1e6, 1e6),
}

# 数量 → 单位归属（answers 里没写 quantity 时按单位反查）
_UNIT_TO_Q = {}
for _q, _table in UNIT_FACTORS.items():
    for _u in _table:
        _UNIT_TO_Q.setdefault(_u, _q)


def _f(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _finding(rule, severity, item, detail, hint):
    return {"id": rule, "severity": severity, "scope": "reasoning",
            "skin": None, "nodes": [str(item)] if item else [],
            "detail": detail, "hint": hint}


def _to_si(value, unit, quantity=None):
    """(si_value, quantity) 或 (None, None)。未知单位不判（不猜）。"""
    v = _f(value)
    if v is None:
        return None, None
    u = str(unit or "").strip()
    q = quantity or _UNIT_TO_Q.get(u)
    if q not in UNIT_FACTORS:
        return None, None
    factor = UNIT_FACTORS[q].get(u)
    if factor is None:
        return None, None
    return v * factor, q


# ---------------------------------------------------------------------------
# 1) unit-magnitude
# ---------------------------------------------------------------------------
def check_units(answers, formulas=None):
    out = []
    for name in sorted(answers):
        item = answers[name] or {}
        si, q = _to_si(item.get("value"), item.get("unit"), item.get("quantity"))
        if si is None:
            continue
        lo, hi = RANGES[q]
        if lo <= si <= hi:
            continue
        formula = (formulas or {}).get(name)
        out.append(_finding(
            "unit-magnitude", "error", name,
            "%s = %s %s（折合 %.6g %s）超出%s合理量程 [%.3g, %.3g]"
            % (name, item.get("value"), item.get("unit"), si,
               {"length": "m", "force": "N", "stress": "Pa", "voltage": "V",
                "current": "A", "resistance": "Ω", "capacitance": "F",
                "inductance": "H", "frequency": "Hz", "time": "s",
                "temperature": "K", "gain": "dB"}[q],
               {"length": "长度", "force": "力", "stress": "应力",
                "voltage": "电压", "current": "电流", "resistance": "电阻",
                "capacitance": "电容", "inductance": "电感",
                "frequency": "频率", "time": "时间", "temperature": "温度",
                "gain": "增益"}[q], lo, hi),
            "单位或量级给错了：检查 mm/m、MPa/Pa、mA/A 的换算%s"
            % ("；应按 %s 算" % formula if formula else "")))
    return out


# ---------------------------------------------------------------------------
# 2) bias-state
# ---------------------------------------------------------------------------
def _region_from_vce(vce, vce_sat):
    if vce is None or vce_sat is None:
        return None
    return "active" if vce > vce_sat else "saturation"


def _region_from_vds(vds, vov):
    if vds is None or vov is None:
        return None
    return "saturation" if vds >= vov else "linear"


def check_bias(declared, kernel):
    out = []
    for name in sorted(declared or {}):
        want = str(declared[name]).lower()
        k = (kernel or {}).get(name) or {}
        got = k.get("region")
        basis = ""
        if got is None:
            if "vce" in k and "vce_sat" in k:
                got = _region_from_vce(_f(k.get("vce")), _f(k.get("vce_sat")))
                basis = "VCE=%.3f V vs VCE(sat)=%.3f V" % (
                    _f(k.get("vce")), _f(k.get("vce_sat")))
            elif "vds" in k and "vov" in k:
                got = _region_from_vds(_f(k.get("vds")), _f(k.get("vov")))
                basis = "VDS=%.3f V vs Vov=%.3f V" % (
                    _f(k.get("vds")), _f(k.get("vov")))
        if got is None:
            continue
        if str(got).lower() == want:
            continue
        out.append(_finding(
            "bias-state", "blocker", name,
            "%s 声明 %s，内核判 %s（%s）" % (name, want, got, basis or "内核 region"),
            "按内核判据重算：BJT 放大区要求 VCE>VCE(sat)；MOS 饱和区要求 "
            "VDS≥Vov=VGS−Vth。判错会把 IC/ID 算成另一区的公式"))
    return out


# ---------------------------------------------------------------------------
# 3) answer-consistency（卡片 ↔ 求解结果 ↔ 图上数字）
# ---------------------------------------------------------------------------
def _rel_diff(a, b):
    scale = max(abs(a), abs(b), 1e-12)
    return abs(a - b) / scale


def _norm_keys(nodes, branches):
    out = {}
    for k, v in (nodes or {}).items():
        x = _f(v)
        if x is not None:
            out[str(k)] = x
    for k, v in (branches or {}).items():
        x = _f(v)
        if x is not None:
            out[str(k)] = x
    return out


def _solve_mna(mna):
    """ee_analyze op=mna → {"node:x": v, "branch:x": i}（失败返回 {}）。"""
    if not mna:
        return {}
    try:
        import ee as _ee
        res = _ee.dispatch(dict(mna, op="mna"))
        data = (res or {}).get("data") or {}
        table = {}
        for node, v in (data.get("voltages") or {}).items():
            x = _f(v)
            if x is not None:
                table["node:%s" % node] = x
                table.setdefault(str(node), x)
        for el in data.get("elements") or []:
            x = _f(el.get("current"))
            if x is not None and el.get("name"):
                table["branch:%s" % el["name"]] = x
        return table
    except Exception:
        return {}


def check_answers(answers, ee_result=None, mna=None, formulas=None):
    """answers（卡片/电脑上的数）与求解结果逐项对账（相对 1e-9）。"""
    out = []
    refs = []
    if ee_result:
        refs.append(("ee_result", _norm_keys(ee_result.get("nodes"),
                                             ee_result.get("branches"))))
    solved = _solve_mna(mna)
    if solved:
        refs.append(("ee_analyze op=mna", solved))
    if not refs:
        return out
    for name in sorted(answers or {}):
        item = answers[name] or {}
        val = _f(item.get("value"))
        si, _q = _to_si(item.get("value"), item.get("unit"),
                        item.get("quantity"))
        cands = [(val, "原值"), (si, "SI 值")] if si is not None else [(val, "原值")]
        ref_key = item.get("ref")
        for src, table in refs:
            key = ref_key if ref_key in table else (
                name if name in table else None)
            if key is None:
                continue
            expect = table[key]
            best = min(cands, key=lambda cv: _rel_diff(cv[0], expect)
                       if cv[0] is not None else 1e9)
            got = best[0]
            if got is None:
                continue
            d = _rel_diff(got, expect)
            if d <= REL_TOL:
                break
            formula = (formulas or {}).get(name)
            out.append(_finding(
                "answer-consistency", "blocker", name,
                "%s：卡片=%s %s，%s=%s（相对差 %.3g）"
                % (name, item.get("value"), item.get("unit") or "", src,
                   "%.9g" % expect, d),
                "图上/卡上/求解三处必须相等。按 %s 重算%s；常见错因："
                "漏乘 β、忽略 λ、级数多算/少算、漏耦合电容"
                % (src, ("（%s）" % formula) if formula else "")))
    return out


# ---------------------------------------------------------------------------
# 4) undetermined
# ---------------------------------------------------------------------------
def check_undetermined(reasoning):
    out = []
    answers = reasoning.get("answers") or {}
    determinate = reasoning.get("determinate")
    missing = list(reasoning.get("missing") or [])
    unknowns = reasoning.get("unknowns")
    equations = reasoning.get("equations")
    if unknowns is not None and equations is not None and unknowns > equations:
        out.append(_finding(
            "undetermined", "blocker", "-",
            "未知数 %s > 方程数 %s：题目静不定/条件不足" % (unknowns, equations),
            "拒答并点名缺的条件：%s；条件不足时任何数值都不可信"
            % ("、".join(missing) or "请补激励/几何/边界条件")))
    if determinate is False and answers:
        out.append(_finding(
            "undetermined", "blocker", "-",
            "声明 determinate=false，却给出了 %d 个数值答案（%s）"
            % (len(answers), "、".join(sorted(answers)[:4])),
            "条件不足必须 ok=false 并指出缺哪个条件：%s；"
            "不允许输出'看起来对'的数"
            % ("、".join(missing) or "未列 missing")))
    return out


# ---------------------------------------------------------------------------
# 5) cross-method
# ---------------------------------------------------------------------------
def check_cross_method(methods):
    out = []
    methods = [m for m in (methods or []) if isinstance(m, dict)]
    if len(methods) < 2:
        return out
    names = sorted(methods[0].get("values") or {})
    for key in names:
        vals = []
        for m in methods:
            v = _f((m.get("values") or {}).get(key))
            if v is not None:
                vals.append((str(m.get("name") or "?"), v))
        if len(vals) < 2:
            continue
        base_name, base = vals[0]
        for other_name, other in vals[1:]:
            d = _rel_diff(base, other)
            if d <= REL_TOL:
                continue
            out.append(_finding(
                "cross-method", "warning", key,
                "%s：%s=%s，%s=%s（相对差 %.3g）"
                % (key, base_name, "%.9g" % base, other_name,
                   "%.9g" % other, d),
                "两路独立解不一致：先查公式/代入值，再查单位；"
                "单路算错无法自证，必须两路对齐"))
    return out


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def check(spec):
    """spec["reasoning"] → [finding, ...]（永不抛异常）。"""
    r = (spec or {}).get("reasoning")
    if not isinstance(r, dict):
        return []
    findings = []
    answers = r.get("answers") or {}
    formulas = r.get("formulas") or {}
    try:
        findings += check_undetermined(r)
    except Exception as exc:
        findings.append({"id": "R-err", "severity": "info", "scope": "reasoning",
                         "skin": None, "nodes": [], "detail": str(exc),
                         "hint": "undetermined 规则自身异常"})
    try:
        findings += check_bias(r.get("region") or {}, r.get("kernel") or {})
    except Exception as exc:
        findings.append({"id": "R-err", "severity": "info", "scope": "reasoning",
                         "skin": None, "nodes": [], "detail": str(exc),
                         "hint": "bias-state 规则自身异常"})
    try:
        findings += check_units(answers, formulas)
    except Exception as exc:
        findings.append({"id": "R-err", "severity": "info", "scope": "reasoning",
                         "skin": None, "nodes": [], "detail": str(exc),
                         "hint": "unit-magnitude 规则自身异常"})
    try:
        findings += check_answers(answers, r.get("ee_result") or {},
                                 r.get("mna"), formulas)
    except Exception as exc:
        findings.append({"id": "R-err", "severity": "info", "scope": "reasoning",
                         "skin": None, "nodes": [], "detail": str(exc),
                         "hint": "answer-consistency 规则自身异常"})
    try:
        findings += check_cross_method(r.get("methods"))
    except Exception as exc:
        findings.append({"id": "R-err", "severity": "info", "scope": "reasoning",
                         "skin": None, "nodes": [], "detail": str(exc),
                         "hint": "cross-method 规则自身异常"})
    return findings
