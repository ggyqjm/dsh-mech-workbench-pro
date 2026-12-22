#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
dsh-mech-workbench —— 数值分析内核 (Phase 1：静定问题)

职责
----
读取一份题目 spec(JSON)，求解静定杆/梁/轴的支座反力、内力图(N/Q/M/T)、
极值位置、截面几何与应力，并给出可核验的 checks；输出严格为单个 JSON 对象。

命令行
------
    <python> analyze.py --spec <spec.json>
    <python> analyze.py --spec-json '<inline json>'

成功 -> stdout 恰好一个 {"ok": true, ...}，退出码 0。
失败 -> stdout 恰好一个 {"ok": false, "error": "...", "detail": "..."}，退出码 1。
任何情况下 stdout 不出现日志/警告/traceback（异常一律转为上述 JSON）。

依赖：标准库 + numpy（禁止 sympy / scipy / matplotlib / pandas）。

=====================================================================
符号约定（与输出 conventions 字段一致）
=====================================================================
坐标：x 自构件左端量起，单位 = units.length。
外载荷：
  point_force.value 为力沿其方向的分量；dir="transverse" 时**向上为正**，
                    dir="axial" 时**向右(+x)为正**。
  distributed.q0/q1 为分布载荷集度(力/长度)，**向上为正**，沿 x 线性变化。
  point_moment.value **逆时针(CCW)为正**。
  point_torque.value 用**右手螺旋沿 +x 为正**。
支座反力：Rx 沿 +x，Ry 沿 +y(向上)，Mz 逆时针为正，Mx 右手螺旋 +x。
内力（截面内力，取左段为研究对象时的内力正方向）：
  N 轴力 **拉为正**；
  Q 剪力 **使微段顺时针转为正**（左段向上/右段向下）；
  M 弯矩 **使下侧受拉为正**（下凹/正弯矩，即左段截面内力矩为逆时针）；
  T 扭矩 **沿 +x 右手螺旋为正**。

由左段平衡可得闭式表达式（本文件全部按此实现）：
  N(x) = -Σ_{a<x} Fx
  Q(x) = +Σ_{a<x} Fy
  M(x) = +Σ_{a<x} [ (x-a)·Fy - Mz ]
  T(x) = -Σ_{a<x} Mx
分布载荷按 [x0, min(x1,x)] 区间解析积分后并入上述求和。
由此自动满足 dM/dx = Q、dQ/dx = q(x)。

=====================================================================
建模与已知限制
=====================================================================
* 平面问题，平衡方程 3 个（ΣFx、ΣFy、ΣM(左端)）；轴(kind="shaft") 追加
  ΣMx=0 共 4 个方程，固定端提供 4 个未知量(Rx,Ry,Mz,Mx)，铰 2、辊轴 1。
* 未知反力数 > 方程数 => determinate=false（Phase 1 不做变形协调/刚度法）。
* 约束不足或机构（秩亏、或载荷无法平衡）=> ok=false。
* 不处理：静不定、塑性、稳定(压杆失稳)、大变形、剪切变形、内力铰(hinge)、
  变截面梁的分段刚度（几何为常量截面；分段结果请拆成多个 spec）。
"""

import sys
import os
import json
import math
import bisect
import sys

import numpy as np

try:  # stdout 必须是 UTF-8，避免中文在 GBK 控制台下被打碎
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

# ---------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------

TINY = 1e-300
POS_TOL_REL = 1e-9          # 位置比较用的相对容差


class SpecError(Exception):
    """模型/参数非法（可读中文原因）。"""

    def __init__(self, msg, detail=""):
        super().__init__(msg)
        self.msg = msg
        self.detail = detail


def _clean(v):
    """把 -0.0 / 极小数清成规整的 0.0，避免输出里出现 -0.0。"""
    if isinstance(v, float):
        if v == 0.0:
            return 0.0
        if not math.isfinite(v):
            raise SpecError("数值溢出：出现非有限值")
    return v


def _clean_obj(o):
    if isinstance(o, dict):
        return {k: _clean_obj(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_clean_obj(v) for v in o]
    if isinstance(o, np.generic):
        o = o.item()
    return _clean(o)


def _rerr(actual, expected, scale):
    """相对误差（分母加保护防 0 除）。"""
    den = max(abs(expected), abs(scale), 1e-12)
    return abs(actual - expected) / den


# ---------------------------------------------------------------------
# 单位（仅用于把结果换算到 units.stress 等声明单位；内部计算自洽）
# ---------------------------------------------------------------------

_LEN_TO_M = {"m": 1.0, "mm": 1e-3, "cm": 1e-2, "dm": 1e-1, "km": 1e3, "in": 0.0254}
_FORCE_TO_N = {"N": 1.0, "kN": 1e3, "MN": 1e6, "kgf": 9.80665, "tf": 9806.65, "lbf": 4.4482216}
_STRESS_TO_PA = {"Pa": 1.0, "kPa": 1e3, "MPa": 1e6, "GPa": 1e9, "N/mm^2": 1e6, "N/mm2": 1e6}

_DEFAULT_UNITS = {"length": "m", "force": "kN", "moment": "kN*m", "stress": "MPa"}


def _norm_unit(u):
    return str(u).strip().replace("·", "*").replace(".", "*").replace(" ", "").replace("²", "^2")


def resolve_units(units):
    """把 units 声明折算为到 SI 的比例因子；未知单位给出警告而非报错。"""
    u = dict(_DEFAULT_UNITS)
    warn = []
    if isinstance(units, dict):
        for k, v in units.items():
            if v is not None:
                u[k] = v
    raw_l, raw_f, raw_s = u["length"], u["force"], u["stress"]
    nl, nf, ns = _norm_unit(raw_l), _norm_unit(raw_f), _norm_unit(raw_s)
    len_to_m = _LEN_TO_M.get(nl)
    if len_to_m is None:
        warn.append("未识别的长度单位 %r，按 m 处理" % raw_l)
        len_to_m = 1.0
    force_to_n = _FORCE_TO_N.get(nf)
    if force_to_n is None:
        warn.append("未识别的力单位 %r，按 N 处理" % raw_f)
        force_to_n = 1.0
    stress_to_pa = _STRESS_TO_PA.get(ns)
    if stress_to_pa is None:
        warn.append("未识别的应力单位 %r，按 Pa 处理" % raw_s)
        stress_to_pa = 1.0
    # 力矩单位：由 力单位×长度单位 推导；仅做一致性提醒
    nm = _norm_unit(u["moment"])
    base_stress_to_pa = force_to_n / (len_to_m ** 2)   # 1 个 base 应力 = ? Pa
    return {
        "declared": {"length": raw_l, "force": raw_f, "moment": u["moment"], "stress": raw_s},
        "len_to_m": len_to_m,
        "force_to_n": force_to_n,
        "stress_to_pa": stress_to_pa,
        "base_stress_to_pa": base_stress_to_pa,
        "moment_norm": nm,
        "warnings": warn,
    }


# ---------------------------------------------------------------------
# 截面几何
# ---------------------------------------------------------------------

_SHAPES = ("rect", "circle", "tube", "ishape")


def _num(params, key, shape, positive=True):
    if key not in params:
        raise SpecError("截面 %s 缺少参数 %r" % (shape, key),
                        "params 应包含 " + str(sorted(params.keys())))
    v = params[key]
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise SpecError("截面参数 %s.%s 必须为数值" % (shape, key))
    v = float(v)
    if not math.isfinite(v):
        raise SpecError("截面参数 %s.%s 非有限值" % (shape, key))
    if positive and v <= 0:
        raise SpecError("截面参数 %s.%s 必须 > 0（实际 %g）" % (shape, key, v))
    return v


def build_section(sec):
    """计算截面几何量（解析式）+ 用于数值积分的宽度函数。

    返回 dict：A, Iy, W, Sy, ymax, Ip, Wp, tau_max_coeff, t_na, integrate(f)
    """
    if not isinstance(sec, dict):
        raise SpecError("section 必须为对象")
    shape = sec.get("shape")
    if shape not in _SHAPES:
        raise SpecError("未知截面形状 %r" % (shape,),
                        "支持的形状：" + ", ".join(_SHAPES))
    params = sec.get("params") or {}
    if not isinstance(params, dict):
        raise SpecError("section.params 必须为对象")
    # E 只影响变形/挠度，静定反力、内力与应力都不需要它。
    # 原先缺 E 直接报错，会让「只求最大弯矩」这类题被无谓拦住，故改为可选。
    E = sec.get("E", None)
    if E is not None:
        if not isinstance(E, (int, float)) or isinstance(E, bool):
            raise SpecError("section.E 必须为数值")
        E = float(E)
        if E <= 0 or not math.isfinite(E):
            raise SpecError("section.E 必须 > 0（实际 %g）" % E)
    material = sec.get("material", None)

    ip = wp = None
    pieces = []      # 用于陀螺积分：[(y0,y1,width 常量)] 或 圆/管专用

    if shape == "rect":
        b = _num(params, "b", shape)
        h = _num(params, "h", shape)
        A = b * h
        Iy = b * h ** 3 / 12.0
        ymax = h / 2.0
        Sy = b * h ** 2 / 8.0
        t_na = b
        def integrate(f):
            return _simpson(lambda y: f(y) * b, -h / 2.0, h / 2.0)
        kind_geo = "rect"

    elif shape == "circle":
        d = _num(params, "d", shape)
        R = d / 2.0
        A = math.pi * d ** 2 / 4.0
        Iy = math.pi * d ** 4 / 64.0
        ymax = d / 2.0
        Sy = d ** 3 / 12.0
        t_na = d
        ip = math.pi * d ** 4 / 32.0
        wp = math.pi * d ** 3 / 16.0
        def integrate(f):
            # y = R sinθ, w·dy = 2R²cos²θ dθ（光滑化处理圆边界）
            g = lambda th: f(R * math.sin(th)) * 2.0 * R * R * math.cos(th) ** 2
            return _simpson(g, -math.pi / 2.0, math.pi / 2.0)
        kind_geo = "circle"

    elif shape == "tube":
        D = _num(params, "D", shape)
        d = _num(params, "d", shape)
        if d >= D:
            raise SpecError("管截面应满足 D > d（实际 D=%g, d=%g）" % (D, d))
        R, r = D / 2.0, d / 2.0
        A = math.pi * (D ** 2 - d ** 2) / 4.0
        Iy = math.pi * (D ** 4 - d ** 4) / 64.0
        ymax = D / 2.0
        Sy = (D ** 3 - d ** 3) / 12.0
        t_na = D - d
        ip = math.pi * (D ** 4 - d ** 4) / 32.0
        wp = math.pi * (D ** 4 - d ** 4) / (16.0 * D)
        def integrate(f):
            g_out = lambda th: f(R * math.sin(th)) * 2.0 * R * R * math.cos(th) ** 2
            g_in = lambda th: f(r * math.sin(th)) * 2.0 * r * r * math.cos(th) ** 2
            return (_simpson(g_out, -math.pi / 2.0, math.pi / 2.0)
                    - _simpson(g_in, -math.pi / 2.0, math.pi / 2.0))
        kind_geo = "tube"

    else:  # ishape
        bf = _num(params, "bf", shape)
        tf = _num(params, "tf", shape)
        hw = _num(params, "hw", shape)
        tw = _num(params, "tw", shape)
        H = 2.0 * tf + hw
        A = 2.0 * bf * tf + hw * tw
        yf = hw / 2.0 + tf / 2.0                      # 翼缘形心到中性轴
        Iy = 2.0 * (bf * tf ** 3 / 12.0 + bf * tf * yf ** 2) + tw * hw ** 3 / 12.0
        ymax = H / 2.0
        Sy = bf * tf * yf + tw * hw ** 2 / 8.0        # 中性轴以上面积对中性轴的静矩
        t_na = tw
        def integrate(f):
            tot = _simpson(lambda y: f(y) * tw, -hw / 2.0, hw / 2.0)
            tot += _simpson(lambda y: f(y) * bf, hw / 2.0, hw / 2.0 + tf)
            tot += _simpson(lambda y: f(y) * bf, -hw / 2.0 - tf, -hw / 2.0)
            return tot
        kind_geo = "ishape"

    W = Iy / ymax
    # τmax = tau_max_coeff · |Q|max / A（由 τ = Q·Sy/(Iy·t_na) 换算）
    tau_max_coeff = A * Sy / (Iy * t_na)

    # F3（v1.8.0 做题审计·单位混乱类）：截面线尺寸按**米**解释。工作台不替用户
    # 换单位，但荒谬量级必须大声——mm/cm 当 m 给（差 10^2~10^6 倍）会静默出
    # 1e-8 级应力，m 当 mm 给会出 1e8 级，都直接毁掉答案（做题六类专项 1b 红）。
    unit_notes = []
    for key, val in params.items():
        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
            if val > 5.0:
                unit_notes.append(
                    "section.%s=%g 量级可疑：本工作台线尺寸按**米**解释，%g m 的截面"
                    "在常见工程题里不出现——疑似把 mm/cm 当 m 给了（应力会小 10^6 倍）；"
                    "请换算成米再提交" % (key, val, val))
            elif val < 1e-3:
                unit_notes.append(
                    "section.%s=%g 量级可疑：小于 1 mm——疑似把 m 当 mm 给了"
                    "（应力会大 10^6 倍）；请换算成米再提交" % (key, val))

    return {
        "shape": shape,
        "params": params,
        "E": E,
        "material": material,
        "A": A, "Iy": Iy, "W": W, "Sy": Sy, "ymax": ymax,
        "Ip": ip, "Wp": wp,
        "tau_max_coeff": tau_max_coeff,
        "t_na": t_na,
        "geometric_kind": kind_geo,
        "unit_notes": unit_notes,
        "integrate": integrate,
    }


# ---------------------------------------------------------------------
# 数值积分（复合 Simpson）
# ---------------------------------------------------------------------

def _simpson(f, a, b, n=400):
    if b == a:
        return 0.0
    if n % 2:
        n += 1
    h = (b - a) / float(n)
    s = f(a) + f(b)
    for i in range(1, n):
        s += (4.0 if i % 2 else 2.0) * f(a + i * h)
    return s * h / 3.0


# ---------------------------------------------------------------------
# 模型装配
# ---------------------------------------------------------------------

_SUPPORT_UNKNOWN = {
    # (平面内力未知量个数, 是否提供扭转约束)
    "fixed": (3, True),
    "pin": (2, False),
    "roller": (1, False),
}
_KINDS = ("bar", "beam", "shaft", "truss", "frame")


def _fnum(obj, key, where, required=True, default=None):
    if key not in obj or obj[key] is None:
        if required:
            raise SpecError("%s 缺少字段 %r" % (where, key))
        return default
    v = obj[key]
    if not isinstance(v, (int, float)) or isinstance(v, bool):
        raise SpecError("%s 的 %s 必须为数值" % (where, key))
    v = float(v)
    if not math.isfinite(v):
        raise SpecError("%s 的 %s 非有限值" % (where, key))
    return v


def build_model(spec):
    """解析 spec -> 支持集、事件集、分布载荷集（含反力占位）。"""
    if not isinstance(spec, dict):
        raise SpecError("spec 必须是 JSON 对象")

    kind = spec.get("kind")
    if kind not in _KINDS:
        raise SpecError("未知构件类型 kind=%r" % (kind,),
                        "支持：" + ", ".join(_KINDS))

    L = _fnum(spec, "length", "spec")
    if L <= 0:
        raise SpecError("构件长度 length 必须 > 0（实际 %g）" % L)

    units = resolve_units(spec.get("units"))

    supports_raw = spec.get("supports")
    if supports_raw is None:
        raise SpecError("缺少 supports 字段")
    if not isinstance(supports_raw, list) or len(supports_raw) == 0:
        raise SpecError("约束不足/机构", "未定义任何支座（supports 为空）")

    tol = POS_TOL_REL * max(L, 1.0)

    supports = []
    for i, s in enumerate(supports_raw):
        if not isinstance(s, dict):
            raise SpecError("supports[%d] 必须为对象" % i)
        st = s.get("type")
        if st not in _SUPPORT_UNKNOWN:
            raise SpecError("未知支座类型 %r（supports[%d]）" % (st, i),
                            "支持：fixed, pin, roller")
        sx = _fnum(s, "x", "supports[%d]" % i)
        if sx < -tol or sx > L + tol:
            raise SpecError("支座位置 x=%g 超出构件区间 [0, %g]" % (sx, L))
        sx = min(max(sx, 0.0), L)
        supports.append({"x": sx, "type": st, "index": i})

    loads_raw = spec.get("loads") or []
    if not isinstance(loads_raw, list):
        raise SpecError("loads 必须为数组")

    events = []       # 集中事件：force / moment / torque
    dists = []        # 分布载荷
    for i, ld in enumerate(loads_raw):
        if not isinstance(ld, dict):
            raise SpecError("loads[%d] 必须为对象" % i)
        t = ld.get("type")
        where = "loads[%d]" % i
        if t == "point_force":
            lx = _fnum(ld, "x", where)
            if lx < -tol or lx > L + tol:
                raise SpecError("%s 位置 x=%g 超出构件区间 [0, %g]" % (where, lx, L))
            d = ld.get("dir", "transverse")
            if d not in ("axial", "transverse"):
                raise SpecError("%s 的 dir=%r 非法" % (where, d), "支持：axial, transverse")
            v = _fnum(ld, "value", where)
            ev = {"x": min(max(lx, 0.0), L), "Fx": 0.0, "Fy": 0.0, "Mz": 0.0, "Mx": 0.0,
                  "tag": where, "jump": True}
            if d == "axial":
                ev["Fx"] = v
            else:
                ev["Fy"] = v
            events.append(ev)
        elif t == "distributed":
            missing = [k for k in ("x0", "x1", "q0")
                       if k not in ld or ld.get(k) is None]
            if missing:
                raise SpecError(
                    "%s（distributed 分布载荷）缺少字段 %s"
                    % (where, "、".join("%r" % k for k in missing)),
                    "distributed 写法：{\"type\":\"distributed\",\"x0\":0,\"x1\":6,\"q0\":-10}"
                    "——均布只需 q0（q1 缺省等于 q0），线性变化再写终点集度 \"q1\"；"
                    "集度向上为正、向下为负，不认 \"value\" 字段。")
            x0 = _fnum(ld, "x0", where)
            x1 = _fnum(ld, "x1", where)
            if x0 > x1:
                x0, x1 = x1, x0
            if x0 < -tol or x1 > L + tol:
                raise SpecError("%s 区间 [%g, %g] 超出构件区间 [0, %g]" % (where, x0, x1, L))
            if x1 - x0 <= 0:
                raise SpecError("%s 的分布区间长度必须 > 0" % where)
            d = ld.get("dir", "transverse")
            if d not in ("axial", "transverse"):
                raise SpecError("%s 的 dir=%r 非法" % (where, d), "支持：axial, transverse")
            q0 = _fnum(ld, "q0", where)
            q1 = _fnum(ld, "q1", where, required=False, default=q0)
            dists.append({"x0": min(max(x0, 0.0), L), "x1": min(max(x1, 0.0), L),
                          "q0": q0, "q1": q1, "dir": d, "tag": where})
        elif t == "point_moment":
            lx = _fnum(ld, "x", where)
            if lx < -tol or lx > L + tol:
                raise SpecError("%s 位置 x=%g 超出构件区间 [0, %g]" % (where, lx, L))
            v = _fnum(ld, "value", where)
            events.append({"x": min(max(lx, 0.0), L), "Fx": 0.0, "Fy": 0.0, "Mz": v, "Mx": 0.0,
                           "tag": where, "jump": v != 0.0})
        elif t == "point_torque":
            lx = _fnum(ld, "x", where)
            if lx < -tol or lx > L + tol:
                raise SpecError("%s 位置 x=%g 超出构件区间 [0, %g]" % (where, lx, L))
            v = _fnum(ld, "value", where)
            events.append({"x": min(max(lx, 0.0), L), "Fx": 0.0, "Fy": 0.0, "Mz": 0.0, "Mx": v,
                           "tag": where, "jump": v != 0.0})
        else:
            raise SpecError("%s 的 type=%r 非法" % (where, t),
                            "支持：point_force, distributed, point_moment, point_torque")

    stations = spec.get("stations") or []
    if not isinstance(stations, list):
        raise SpecError("stations 必须为数组")
    st_list = []
    for i, s in enumerate(stations):
        if not isinstance(s, (int, float)) or isinstance(s, bool):
            raise SpecError("stations[%d] 必须为数值" % i)
        sx = float(s)
        if not math.isfinite(sx):
            raise SpecError("stations[%d] 非有限值" % i)
        if sx < -tol or sx > L + tol:
            raise SpecError("stations[%d]=%g 超出构件区间 [0, %g]" % (i, sx, L))
        st_list.append(min(max(sx, 0.0), L))

    return {
        "kind": kind, "L": L, "units": units, "supports": supports,
        "events": events, "dists": dists, "stations": st_list, "tol": tol,
    }


# ---------------------------------------------------------------------
# 平衡方程与反力求解
# ---------------------------------------------------------------------

def _dist_resultant(d):
    """整段分布载荷的合力与对 x=0 的力矩（∫t·q dt），向上/正向为正。"""
    s = d["x1"] - d["x0"]
    k = (d["q1"] - d["q0"]) / s
    F = d["q0"] * s + k * s * s / 2.0
    tq = d["x0"] * (d["q0"] * s + k * s * s / 2.0) + d["q0"] * s * s / 2.0 + k * s ** 3 / 3.0
    return F, tq


def solve_reactions(model, geo):
    """装配平衡方程，用 numpy 最小二乘求解，并做秩/残差检查。"""
    L, kind = model["L"], model["kind"]
    shaft_mode = (kind == "shaft")
    n_eq = 4 if shaft_mode else 3

    # 未知量布局
    layout = []
    n_unk = 0
    for s in model["supports"]:
        n_fixed = _SUPPORT_UNKNOWN[s["type"]][0]
        cols = {"Rx": None, "Ry": None, "Mz": None, "Mx": None}
        if s["type"] == "fixed":
            cols["Rx"], cols["Ry"], cols["Mz"] = n_unk, n_unk + 1, n_unk + 2
            n_unk += 3
            if shaft_mode:
                cols["Mx"] = n_unk
                n_unk += 1
        elif s["type"] == "pin":
            cols["Rx"], cols["Ry"] = n_unk, n_unk + 1
            n_unk += 2
        else:
            cols["Ry"] = n_unk
            n_unk += 1
        layout.append(cols)

    total_unknowns = n_unk
    torsion_active = shaft_mode or any(abs(e["Mx"]) > 0.0 for e in model["events"])

    # 载荷合力（不含反力）
    Fx_l = sum(e["Fx"] for e in model["events"])
    Fy_l = sum(e["Fy"] for e in model["events"])
    M0_l = sum(e["Mz"] + e["x"] * e["Fy"] for e in model["events"])
    Mx_l = sum(e["Mx"] for e in model["events"])
    for d in model["dists"]:
        F, tq = _dist_resultant(d)
        if d["dir"] == "axial":
            Fx_l += F
        else:
            Fy_l += F
            M0_l += tq

    # 载荷量级（用于容差）
    load_scale = 0.0
    for e in model["events"]:
        load_scale += abs(e["Fx"]) + abs(e["Fy"]) + abs(e["Mz"]) / max(L, 1.0) + abs(e["Mx"]) / max(L, 1.0)
    for d in model["dists"]:
        F, tq = _dist_resultant(d)
        load_scale += abs(F) + abs(tq) / max(L, 1.0)
    load_scale = max(load_scale, 1e-12)

    # 非轴类模型：外扭矩之和必须自平衡
    if (not shaft_mode) and torsion_active:
        if abs(Mx_l) > 1e-8 * max(load_scale, abs(Mx_l)):
            raise SpecError(
                "扭矩不平衡：非轴类模型（kind=%s）没有扭转约束" % kind,
                "外扭矩之和 ΣMx = %g，无法平衡；请改用 kind=\"shaft\" 并设置固定端" % Mx_l)

    # 静定判定：未知反力数 > 平衡方程数
    if total_unknowns > n_eq:
        return {
            "determinate": False,
            "unsupported": ["静不定：本工具 Phase 1 覆盖静定问题，需变形协调或刚度法"],
            "total_unknowns": total_unknowns,
            "n_eq": n_eq,
        }

    A = np.zeros((n_eq, max(total_unknowns, 1)))
    b = np.zeros(n_eq)
    for si, s in enumerate(model["supports"]):
        cols = layout[si]
        x = s["x"]
        if cols["Rx"] is not None:
            A[0, cols["Rx"]] = 1.0
        if cols["Ry"] is not None:
            A[1, cols["Ry"]] = 1.0
            A[2, cols["Ry"]] = x
        if cols["Mz"] is not None:
            A[2, cols["Mz"]] = 1.0
        if shaft_mode and cols["Mx"] is not None:
            A[3, cols["Mx"]] = 1.0
    b[0] = -Fx_l
    b[1] = -Fy_l
    b[2] = -M0_l
    if shaft_mode:
        b[3] = -Mx_l

    A_use = A[:, :total_unknowns] if total_unknowns > 0 else A[:, :0]
    if total_unknowns == 0:
        raise SpecError("约束不足/机构", "未定义任何支座")

    # 支座位置重复 -> 约束重复（建模错误，直接判机构）
    sp = model["supports"]
    for i in range(len(sp)):
        for j in range(i + 1, len(sp)):
            if abs(sp[i]["x"] - sp[j]["x"]) <= model["tol"]:
                raise SpecError("约束不足/机构",
                                "支座约束重复：supports[%d] 与 supports[%d] 位于同一位置 x=%g"
                                % (i, j, sp[i]["x"]))

    rank = int(np.linalg.matrix_rank(A_use))
    sol, _res, _rk, _sv = np.linalg.lstsq(A_use, b, rcond=None)
    resid = float(np.linalg.norm(A_use @ sol - b))
    denom = max(float(np.linalg.norm(b)), 1e-12)
    # 先看载荷能否平衡：不能平衡 => 缺少必要约束方向（机构/约束不足）
    if resid > 1e-7 * denom:
        raise SpecError(
            "约束不足/机构",
            "平衡方程无法满足（残差 %.3e，载荷范数 %.3e）：支座方向无法承担该载荷组合" % (resid, denom))
    # 载荷可平衡但约束方向线性相关 => 多余约束（静不定），不编造结果
    if rank < total_unknowns:
        return {
            "determinate": False,
            "unsupported": [
                "静不定：本工具 Phase 1 覆盖静定问题，需变形协调或刚度法",
                "支承约束方向线性相关（秩 %d < 未知反力数 %d）：存在多余约束或缺失约束方向，"
                "反力不能由平衡方程唯一确定" % (rank, total_unknowns),
            ],
            "total_unknowns": total_unknowns,
            "n_eq": n_eq,
        }

    reactions = []
    for si, s in enumerate(model["supports"]):
        cols = layout[si]
        rec = {"x": s["x"], "type": s["type"], "Rx": 0.0, "Ry": 0.0, "Mz": 0.0}
        if shaft_mode:
            rec["Mx"] = 0.0
        if cols["Rx"] is not None:
            rec["Rx"] = float(sol[cols["Rx"]])
        if cols["Ry"] is not None:
            rec["Ry"] = float(sol[cols["Ry"]])
        if cols["Mz"] is not None:
            rec["Mz"] = float(sol[cols["Mz"]])
        if shaft_mode and cols["Mx"] is not None:
            rec["Mx"] = float(sol[cols["Mx"]])
        reactions.append(rec)

    return {
        "determinate": True,
        "reactions": reactions,
        "total_unknowns": total_unknowns,
        "n_eq": n_eq,
        "torsion_active": torsion_active,
        "load_scale": load_scale,
        "resid_rel": resid / denom,
        "rank": rank,
        "sums": {"Fx_l": Fx_l, "Fy_l": Fy_l, "M0_l": M0_l, "Mx_l": Mx_l},
    }


# ---------------------------------------------------------------------
# 内力计算
# ---------------------------------------------------------------------

def make_event_list(model, reactions):
    """把反力并入事件集合（求解内力用）。"""
    evs = [dict(e) for e in model["events"]]
    for s, r in zip(model["supports"], reactions):
        if r["Rx"] or r["Ry"] or r["Mz"] or r.get("Mx"):
            evs.append({"x": s["x"], "Fx": r["Rx"], "Fy": r["Ry"], "Mz": r["Mz"],
                        "Mx": r.get("Mx", 0.0), "tag": "reaction@%g" % s["x"],
                        "jump": True})
    return evs


def internal_at(x, include_at, evs, dists, tol):
    """按符号约定计算某截面内力。include_at=True 表示位于该 x 的集中事件计入左段(x+侧)。"""
    N = Q = M = T = 0.0
    for e in evs:
        if e["Fx"] == 0.0 and e["Fy"] == 0.0 and e["Mz"] == 0.0 and e["Mx"] == 0.0:
            continue
        left = (e["x"] <= x + tol) if include_at else (e["x"] < x - tol)
        if not left:
            continue
        N += -e["Fx"]
        Q += e["Fy"]
        M += (x - e["x"]) * e["Fy"] - e["Mz"]
        T += -e["Mx"]
    for d in dists:
        xa = min(d["x1"], x)
        s = xa - d["x0"]
        if s <= 0.0:
            continue
        span = d["x1"] - d["x0"]
        k = (d["q1"] - d["q0"]) / span
        F = d["q0"] * s + k * s * s / 2.0
        if d["dir"] == "axial":
            N += -F
        else:
            tq = d["x0"] * (d["q0"] * s + k * s * s / 2.0) + d["q0"] * s * s / 2.0 + k * s ** 3 / 3.0
            Q += F
            M += x * F - tq
    return N, Q, M, T


def critical_xs(model):
    xs = {0.0, model["L"]}
    for s in model["supports"]:
        xs.add(s["x"])
    for e in model["events"]:
        xs.add(e["x"])
    for d in model["dists"]:
        xs.add(d["x0"])
        xs.add(d["x1"])
    for s in model["stations"]:
        xs.add(s)
    return sorted(xs)


def has_jump_at(x, evs, tol):
    for e in evs:
        if abs(e["x"] - x) <= tol and e["jump"] and (e["Fx"] or e["Fy"] or e["Mz"] or e["Mx"]):
            return True
    return False


def build_diagrams(model, evs):
    """分段 + 间断点重复点，按 x 升序。返回 {channel: [{'x':..,'value':..}, ...]}"""
    L = model["L"]
    tol = model["tol"]
    xs = critical_xs(model)
    dists = model["dists"]

    samples = []   # (x, include_at)
    for x in xs:
        is_left_end = x <= tol
        is_right_end = abs(x - L) <= tol
        if is_left_end and not is_right_end:
            samples.append((x, True))
        elif is_right_end and not is_left_end:
            samples.append((x, False))
        elif is_left_end and is_right_end:
            samples.append((x, True))
        else:
            if has_jump_at(x, evs, tol):
                samples.append((x, False))
                samples.append((x, True))
            else:
                samples.append((x, False))

    # 区间内加密：与分布载荷重叠的区间 >= 20 段
    fine = []
    for i in range(len(xs) - 1):
        a, b = xs[i], xs[i + 1]
        if b - a <= 1e-15:
            continue
        n = 20 if any(min(d["x1"], b) > max(d["x0"], a) for d in dists) else 3
        for k in range(1, n):
            fine.append((a + (b - a) * k / float(n), False))
    samples.extend(fine)

    samples.sort(key=lambda p: (p[0], 0 if not p[1] else 1))
    # 去重
    uniq = []
    for x, inc in samples:
        if uniq and abs(uniq[-1][0] - x) <= 1e-15 and uniq[-1][1] == inc:
            continue
        uniq.append((x, inc))

    diagrams = {"N": [], "Q": [], "M": [], "T": []}
    for x, inc in uniq:
        N, Q, M, T = internal_at(x, inc, evs, dists, tol)
        diagrams["N"].append({"x": x, "value": N})
        diagrams["Q"].append({"x": x, "value": Q})
        diagrams["M"].append({"x": x, "value": M})
        diagrams["T"].append({"x": x, "value": T})
    return diagrams


# ---------------------------------------------------------------------
# 极值
# ---------------------------------------------------------------------

def _ternary(f, a, b, want_max, iters=200):
    lo, hi = a, b
    for _ in range(iters):
        if hi - lo <= 1e-14 * max(abs(lo), abs(hi), 1.0):
            break
        m1 = lo + (hi - lo) / 3.0
        m2 = hi - (hi - lo) / 3.0
        f1, f2 = f(m1), f(m2)
        if want_max:
            if f1 < f2:
                lo = m1
            else:
                hi = m2
        else:
            if f1 > f2:
                lo = m1
            else:
                hi = m2
    xm = 0.5 * (lo + hi)
    return xm, f(xm)


def compute_extrema(model, evs, diagrams):
    """极值：含跨中/支座/Q=0 处 M 极值，位置用三分搜索精确化。"""
    L, tol = model["L"], model["tol"]
    dists = model["dists"]
    xs = critical_xs(model)
    if xs[0] > 0.0:
        xs = [0.0] + xs
    if xs[-1] < L:
        xs = xs + [L]

    def f(ch, x):
        return internal_at(x, False, evs, dists, tol)[{"N": 0, "Q": 1, "M": 2, "T": 3}[ch]]

    cands = {ch: [] for ch in ("N", "Q", "M", "T")}
    qzero = []
    # 候选点带来源优先级 prio：解析求根(3) > 图上的临界点(2) > 网格点(1) > 三分搜索(0)
    # 数值并列时优先采用解析位置，避免三分搜索在浮点“平顶”上位置漂移。
    for ch in cands:
        for pt in diagrams[ch]:
            cands[ch].append((pt["x"], pt["value"], 2))

    NGRID = 60
    for i in range(len(xs) - 1):
        c0, c1 = xs[i], xs[i + 1]
        if c1 - c0 <= 1e-15:
            continue

        # 子区间内取值的“侧”规则：区间内部（含左端）集中事件都属于左段 => include_at=True；
        # 只有恰好落在右端点时取 x- 侧（该点右侧的间断值由下一个子区间的左端覆盖）。
        def fsub(ch, x, _c1=c1):
            inc = abs(x - _c1) > 1e-15 * max(abs(_c1), 1.0)
            return internal_at(x, inc, evs, dists, tol)[{"N": 0, "Q": 1, "M": 2, "T": 3}[ch]]

        grid = [c0 + (c1 - c0) * k / float(NGRID) for k in range(NGRID + 1)]
        for ch in cands:
            vals = [fsub(ch, x) for x in grid]
            for k, v in enumerate(vals):
                cands[ch].append((grid[k], v, 1))
            for k in range(1, NGRID):
                if vals[k] >= vals[k - 1] and vals[k] >= vals[k + 1] and \
                        (vals[k] > vals[k - 1] or vals[k] > vals[k + 1]):
                    xm, vm = _ternary(lambda t: fsub(ch, t), grid[k - 1], grid[k + 1], True)
                    cands[ch].append((xm, vm, 0))
                if vals[k] <= vals[k - 1] and vals[k] <= vals[k + 1] and \
                        (vals[k] < vals[k - 1] or vals[k] < vals[k + 1]):
                    xm, vm = _ternary(lambda t: fsub(ch, t), grid[k - 1], grid[k + 1], False)
                    cands[ch].append((xm, vm, 0))

        # M 的极值补充：显式求 Q 变号点（Q=0 处 M 取极值）
        NG = 200
        gx = [c0 + (c1 - c0) * k / float(NG) for k in range(NG + 1)]
        gq = [fsub("Q", x) for x in gx]
        for k in range(NG):
            if gq[k] * gq[k + 1] < 0.0:
                lo, hi = gx[k], gx[k + 1]
                flo = gq[k]
                for _ in range(200):
                    mid = 0.5 * (lo + hi)
                    fm = fsub("Q", mid)
                    if flo * fm <= 0.0:
                        hi = mid
                    else:
                        lo, flo = mid, fm
                xz = 0.5 * (lo + hi)
                qzero.append(xz)
                cands["M"].append((xz, fsub("M", xz), 3))

    # Q/N 的极值补充：分布载荷集度 q(x)=0 处 Q（或 N）取极值，直接解析求根
    for d in dists:
        if d["q0"] * d["q1"] < 0.0:
            span = d["x1"] - d["x0"]
            t = d["x0"] + span * (-d["q0"]) / (d["q1"] - d["q0"])
            if d["x0"] < t < d["x1"]:
                ch_q = "N" if d["dir"] == "axial" else "Q"
                cands[ch_q].append((t, f(ch_q, t), 3))

    out = {}
    scale = {ch: max([abs(v) for _, v, _p in cands[ch]] + [0.0]) for ch in cands}
    for ch in cands:
        pts = cands[ch]
        if not pts:
            continue
        tol_v = 1e-12 * max(scale[ch], 1.0)

        def _pick(want_max):
            key = (max if want_max else min)(v for _, v, _p in pts)
            band = [(x, v, p) for x, v, p in pts
                    if ((v >= key - tol_v) if want_max else (v <= key + tol_v))]
            if want_max:
                band.sort(key=lambda t: (-t[1], -t[2], t[0]))
            else:
                band.sort(key=lambda t: (t[1], -t[2], t[0]))
            return band[0][0], band[0][1]

        xmax, vmax = _pick(True)
        xmin, vmin = _pick(False)
        rec = {
            "max": vmax, "max_x": xmax,
            "min": vmin, "min_x": xmin,
        }
        if ch == "M":
            absmax = max(abs(v) for _, v, _p in pts)
            band = [(x, v, p) for x, v, p in pts if abs(abs(v) - absmax) <= tol_v]
            band.sort(key=lambda t: (-abs(t[1]), -t[2], t[0]))
            rec["abs_max"] = abs(band[0][1])
            rec["abs_max_x"] = band[0][0]
        out[ch] = rec
    out["_q_zero_x"] = qzero
    return out


# ---------------------------------------------------------------------
# 应力
# ---------------------------------------------------------------------

def compute_stresses(geo, diagrams, extrema, units):
    A, Iy, W, ymax = geo["A"], geo["Iy"], geo["W"], geo["ymax"]
    base_to_stress = units["base_stress_to_pa"] / units["stress_to_pa"]

    # 沿 x 扫描 N 与 M 的组合，取极值纤维应力最大处
    # σ(x,y) = N/A + M·y/Iy ；|σ| 的最大值 = |M|/W + |N|/A（出现在 y = ±ymax 之一）
    best = None
    pts = diagrams["M"]
    n_by_x = {round(p["x"], 12): p["value"] for p in diagrams["N"]}
    for p in pts:
        x = p["x"]
        Mv = p["value"]
        Nv = n_by_x.get(round(p["x"], 12), 0.0)
        s_bend = abs(Mv) * ymax / Iy          # base 单位（力/长度²）
        s_axial = abs(Nv) / A
        tot = s_bend + s_axial
        if best is None or tot > best[0]:
            # 取 |σ| 较大的那根纤维
            s_pos = Mv * ymax / Iy + Nv / A
            s_neg = -Mv * ymax / Iy + Nv / A
            y = ymax if abs(s_pos) >= abs(s_neg) else -ymax
            best = (tot, x, y, s_bend, s_axial, Nv, Mv)
    if best is None:
        return {}

    tot, x_star, y_star, s_bend, s_axial, Nv, Mv = best
    sigma_max = tot * base_to_stress
    sigma_bending = s_bend * base_to_stress
    sigma_axial = s_axial * base_to_stress

    Qabs = max([abs(p["value"]) for p in diagrams["Q"]] + [0.0])
    qx = 0.0
    for p in diagrams["Q"]:
        if abs(p["value"]) >= Qabs - 1e-12 * max(Qabs, 1.0):
            qx = p["x"]
            break
    tau_max = geo["tau_max_coeff"] * Qabs / A * base_to_stress

    res = {
        "sigma_max": sigma_max,
        "sigma_max_x": x_star,
        "sigma_max_y": y_star,
        "sigma_bending": sigma_bending,
        "sigma_axial": sigma_axial,
        "sigma_N": Nv,
        "sigma_M": Mv,
        "tau_max": tau_max,
        "tau_max_x": qx,
        "tau_max_Q": Qabs,
        "tau_max_coeff": geo["tau_max_coeff"],
    }
    if geo["Wp"]:
        Tabs = max([abs(p["value"]) for p in diagrams["T"]] + [0.0])
        res["tau_torsion_max"] = Tabs / geo["Wp"] * base_to_stress
    return res


# ---------------------------------------------------------------------
# checks
# ---------------------------------------------------------------------

def geometric_checks(geo):
    """仅依赖截面几何的 checks（静不定分支也给得出）。"""
    A_n, ydA, y2dA = section_integrals(geo)
    checks = []
    checks.append({
        "name": "截面面积一致性 ∫dA=A",
        "expected": geo["A"], "actual": A_n,
        "rel_error": _rerr(A_n, geo["A"], geo["A"]),
        "pass": _rerr(A_n, geo["A"], geo["A"]) < 1e-8,
        "note": "数值积分核对解析面积",
    })
    checks.append({
        "name": "中性轴过形心 ∫y dA=0",
        "expected": 0.0, "actual": ydA,
        "rel_error": abs(ydA) / max(geo["ymax"] * geo["A"], 1e-12),
        "pass": abs(ydA) / max(geo["ymax"] * geo["A"], 1e-12) < 1e-8,
        "note": "",
    })
    checks.append({
        "name": "惯性矩一致性 ∫y²dA=Iy",
        "expected": geo["Iy"], "actual": y2dA,
        "rel_error": _rerr(y2dA, geo["Iy"], geo["Iy"]),
        "pass": _rerr(y2dA, geo["Iy"], geo["Iy"]) < 1e-8,
        "note": "",
    })
    return checks


def section_integrals(geo):
    """对截面做数值条带积分（圆/管用 θ 代换光滑化），返回 ∫dA, ∫y dA, ∫y²dA。"""
    integ = geo["integrate"]
    A_n = integ(lambda y: 1.0)
    ydA = integ(lambda y: y)
    y2dA = integ(lambda y: y * y)
    return A_n, ydA, y2dA


def build_checks(model, geo, solve, evs, diagrams, extrema):
    checks = []
    L = model["L"]
    tol = model["tol"]
    reactions = solve["reactions"]
    sums = solve["sums"]
    load_scale = solve["load_scale"]

    # 1) ΣFx = 0 / 2) ΣFy = 0 / 3) ΣM(左端) = 0
    act_fx = sum(r["Rx"] for r in reactions) + sums["Fx_l"]
    act_fy = sum(r["Ry"] for r in reactions) + sums["Fy_l"]
    act_m0 = sum(r["Mz"] + r["x"] * r["Ry"] for r in reactions) + sums["M0_l"]
    sc_f = max(load_scale, abs(sums["Fx_l"]), 1e-12)
    sc_m = max(load_scale * max(L, 1e-9), abs(sums["M0_l"]), 1e-12)
    for name, act, sc in (("ΣFx=0", act_fx, sc_f), ("ΣFy=0", act_fy, sc_f),
                          ("ΣM(对左端)=0", act_m0, sc_m)):
        e = _rerr(act, 0.0, sc)
        checks.append({"name": name, "expected": 0.0, "actual": act, "rel_error": e,
                       "pass": e < 1e-8, "note": ""})

    if solve.get("torsion_active"):
        act_mx = sum(r.get("Mx", 0.0) for r in reactions) + sums["Mx_l"]
        e = _rerr(act_mx, 0.0, max(load_scale, abs(sums["Mx_l"]), 1e-12))
        checks.append({"name": "ΣMx=0(扭转)", "expected": 0.0, "actual": act_mx,
                       "rel_error": e, "pass": e < 1e-8, "note": "轴类模型"})

    # 4) dM/dx = Q（数值差分抽查）
    xs = critical_xs(model)
    samples = []
    for i in range(len(xs) - 1):
        c0, c1 = xs[i], xs[i + 1]
        if c1 - c0 <= 1e-9 * max(L, 1.0):
            continue
        samples.append(0.5 * (c0 + c1))
    if not samples:
        samples = [0.5 * L]
    qscale = max([abs(p["value"]) for p in diagrams["Q"]] + [1e-12])
    h = max(1e-6 * L, 1e-12 * L)
    worst = 0.0
    worst_x = samples[0]
    worst_num = 0.0
    worst_q = 0.0
    for x in samples:
        M1 = internal_at(x + h, False, evs, model["dists"], tol)[2]
        M2 = internal_at(x - h, False, evs, model["dists"], tol)[2]
        num = (M1 - M2) / (2.0 * h)
        qx = internal_at(x, False, evs, model["dists"], tol)[1]
        e = _rerr(num, qx, qscale)
        if e > worst:
            worst, worst_x, worst_num, worst_q = e, x, num, qx
    checks.append({"name": "dM/dx=Q（数值差分抽查 %d 点）" % len(samples),
                   "expected": worst_q, "actual": worst_num,
                   "rel_error": worst, "pass": worst < 1e-5,
                   "note": "最差样本 x=%g（中心差分 h=%g）" % (worst_x, h)})

    # 5) 简支端 M=0（铰/辊轴支座处）
    mscale = max([abs(p["value"]) for p in diagrams["M"]] + [1e-12])
    hinge_xs = sorted({s["x"] for s in model["supports"] if s["type"] in ("pin", "roller")})
    if hinge_xs:
        worst = 0.0
        worst_x = hinge_xs[0]
        for hx in hinge_xs:
            inc = hx <= tol            # 左端取 x+ 侧，其余取 x- 侧（支座是集中力，M 连续）
            Mv = internal_at(hx, inc, evs, model["dists"], tol)[2]
            e = abs(Mv) / max(mscale, 1e-12)
            if e > worst:
                worst, worst_x = e, hx
        checks.append({"name": "简支端 M=0",
                       "expected": 0.0,
                       "actual": internal_at(worst_x, worst_x <= tol, evs, model["dists"], tol)[2],
                       "rel_error": worst, "pass": worst < 1e-8,
                       "note": "铰/辊轴支座 x=%s" % ", ".join("%g" % v for v in hinge_xs)})

    # 6) 截面应力分布核对 ∫σdA=N 与 ∫yσdA=M
    A, Iy = geo["A"], geo["Iy"]
    integ = geo["integrate"]
    A_n, ydA, y2dA = section_integrals(geo)

    mx = (extrema.get("M") or {}).get("abs_max_x", 0.0)
    Nv, _Qv, Mv, _Tv = internal_at(mx, abs(mx - L) > tol, evs, model["dists"], tol)
    int_sigma = integ(lambda y: Nv / A + Mv * y / Iy)
    int_ysigma = integ(lambda y: y * (Nv / A + Mv * y / Iy))
    # 相对误差的分母取“量级最大的一项”，避免 N 或 M 为 0 时被噪声放大
    sc_n = max(abs(Nv), abs(Mv) * geo["ymax"] * A_n / Iy, 1e-12)
    sc_m = max(abs(Mv), abs(Nv) * geo["ymax"], 1e-12)
    e1 = _rerr(int_sigma, Nv, sc_n)
    e2 = _rerr(int_ysigma, Mv, sc_m)
    checks.append({"name": "∫σdA=N（线性正应力 σ=N/A+M·y/Iy）",
                   "expected": Nv, "actual": int_sigma, "rel_error": e1,
                   "pass": e1 < 1e-8, "note": "截面 x=%g（数值条带积分）" % mx})
    checks.append({"name": "∫yσdA=M（同上）",
                   "expected": Mv, "actual": int_ysigma, "rel_error": e2,
                   "pass": e2 < 1e-8, "note": "截面 x=%g（数值条带积分）" % mx})

    # 7) 力平衡残差（求解质量）
    checks.append({"name": "平衡方程求解残差 ||A·r-b||/||b||",
                   "expected": 0.0, "actual": solve.get("resid_rel", 0.0),
                   "rel_error": solve.get("resid_rel", 0.0),
                   "pass": solve.get("resid_rel", 0.0) < 1e-9,
                   "note": "numpy lstsq，未知量 %d / 方程 %d" % (solve["total_unknowns"], solve["n_eq"])})
    return checks


# ---------------------------------------------------------------------
# 变形层：梁的挠度/转角（力法 + 分段精确积分）、轴扭转角、桁架/刚架
# ---------------------------------------------------------------------

def _gauss(f, a, b, n=12):
    """[a,b] 上的 Gauss-Legendre 积分；f 为多项式时（≤2n-1 次）精确。"""
    if b <= a:
        return 0.0
    xs, ws = np.polynomial.legendre.leggauss(n)
    mid, half = 0.5 * (a + b), 0.5 * (b - a)
    return float(half * sum(w * f(mid + half * t) for t, w in zip(xs, ws)))


def _gauss_w(f, a, b, x, n=12):
    """∫_a^b (x-s)·f(s) ds（双重积分里的二阶矩，同样对多项式精确）。"""
    if b <= a:
        return 0.0
    xs, ws = np.polynomial.legendre.leggauss(n)
    mid, half = 0.5 * (a + b), 0.5 * (b - a)
    return float(half * sum(w * (x - (mid + half * t)) * f(mid + half * t)
                            for t, w in zip(xs, ws)))


def _seg_section(s, where):
    """segments[i] 的 (E, Iy)；支持直接给 I 或内联 section。"""
    E = s.get("E")
    I = s.get("I")
    if I is None and isinstance(s.get("section"), dict):
        g2 = build_section(s["section"])
        I = g2["Iy"]
        if E is None:
            E = g2.get("E")
    if E is None:
        raise SpecError("%s 缺 E：变形不可算" % where,
                        "分段变形需要每段的 E（或 section.E）")
    if I is None:
        raise SpecError("%s 缺 I（或 section）" % where)
    E, I = float(E), float(I)
    if E <= 0 or I <= 0:
        raise SpecError("%s 的 E、I 必须 > 0" % where)
    return E, I


def build_ei_profile(model, geo, spec, units):
    """返回 (断点列表, EI(x))；EI 用 SI（N·m²），x 用声明长度单位。

    E 按 units.stress 解释（金标准里 section.E=200000 即 200 GPa）。
    缺 E 且没有 segments 时退回 EI=1：静不定反力与内力在等截面下与 EI 无关，
    这样力法仍能解；变形是否可信由调用方用 `ei_known` 判断。
    """
    len_to_m = units["len_to_m"]
    s_to_pa = units["stress_to_pa"]
    L = model["L"]
    segs = spec.get("segments")
    if not segs:
        E = geo.get("E")
        if E is None:
            return [0.0, L], (lambda x: 1.0)
        return [0.0, L], (lambda x: float(E) * s_to_pa * geo["Iy"] * len_to_m ** 4)
    if not isinstance(segs, list) or not segs:
        raise SpecError("segments 必须是非空数组")
    spans = []
    for i, s in enumerate(segs):
        if not isinstance(s, dict):
            raise SpecError("segments[%d] 必须为对象" % i)
        x0 = _fnum(s, "x0", "segments[%d]" % i)
        x1 = _fnum(s, "x1", "segments[%d]" % i)
        if x1 <= x0:
            raise SpecError("segments[%d] 的 x1 必须 > x0" % i)
        E, I = _seg_section(s, "segments[%d]" % i)
        spans.append((x0, x1, E * s_to_pa * I * len_to_m ** 4))
    spans.sort(key=lambda t: t[0])
    breaks = {0.0, L}
    for x0, x1, _ in spans:
        if x0 < -model["tol"] or x1 > L + model["tol"]:
            raise SpecError("segments 区间 [%g, %g] 超出 [0, %g]" % (x0, x1, L))
        breaks.add(max(0.0, min(L, x0)))
        breaks.add(max(0.0, min(L, x1)))

    def ei_at(x):
        for x0, x1, v in spans:
            if x0 - 1e-12 <= x <= x1 + 1e-12:
                return v
        return spans[-1][2] if x > spans[-1][1] else spans[0][2]

    return sorted(breaks), ei_at


def _primary_split(model):
    """把支座分成静定的主体系与多余约束（梁/轴的一维情形）。"""
    sp = sorted(model["supports"], key=lambda s: s["x"])
    if not sp:
        raise SpecError("约束不足/机构", "未定义任何支座")
    fixed = [s for s in sp if s["type"] == "fixed"]
    if fixed:
        return [fixed[0]], [s for s in sp if s is not fixed[0]]
    if len(sp) < 2:
        raise SpecError("约束不足/机构", "仅一个铰支/辊支座：梁可绕该点转动")
    return sp[:2], sp[2:]


def _primary_react_events(model, prim, events, dists):
    """主体系在给定载荷下的反力事件（一维平衡：ΣFy、ΣM(x=0)）。"""
    Fy_l = sum(e["Fy"] for e in events)
    M0_l = sum(e["Mz"] + e["x"] * e["Fy"] for e in events)
    for d in dists:
        if d["dir"] == "axial":
            continue
        F, tq = _dist_resultant(d)
        Fy_l += F
        M0_l += tq
    out = []
    if len(prim) == 1:
        xf = prim[0]["x"]
        Ry = -Fy_l
        Mz = -(M0_l + xf * Ry)
        out.append({"x": xf, "Fx": 0.0, "Fy": Ry, "Mz": Mz, "Mx": 0.0,
                    "tag": "primary", "jump": True})
        return out
    xa, xb = prim[0]["x"], prim[1]["x"]
    if abs(xb - xa) <= model["tol"]:
        raise SpecError("约束不足/机构", "主体系两个支座位于同一位置")
    Ra = (M0_l - xb * Fy_l) / (xb - xa)
    Rb = -Fy_l - Ra
    for x, R in ((xa, Ra), (xb, Rb)):
        out.append({"x": x, "Fx": 0.0, "Fy": R, "Mz": 0.0, "Mx": 0.0,
                    "tag": "primary", "jump": True})
    return out


def _march(Mf, ei_at, breaks, xq):
    """从 x=0 两次积分 EI·v''=M；返回 (v, θ) 的查询函数（初值 0/0）。"""
    bs = sorted(set(round(b, 12) for b in breaks))
    th = [0.0]
    vv = [0.0]

    def f(s):
        return Mf(s) / ei_at(s)

    for k in range(len(bs) - 1):
        a, b = bs[k], bs[k + 1]
        h = b - a
        th.append(th[-1] + _gauss(f, a, b))
        vv.append(vv[-1] + th[-2] * h + _gauss_w(f, a, b, b))
    idx = [bisect.bisect_right(bs, q) - 1 for q in xq]

    def at(q):
        i = min(max(bisect.bisect_right(bs, q) - 1, 0), len(bs) - 2)
        a = bs[i]
        return (vv[i] + th[i] * (q - a) + _gauss_w(f, a, q, q),
                th[i] + _gauss(f, a, q))

    return at, bs, th, vv, idx


def beam_deformation(model, geo, spec, units, reactions):
    """梁的 v(x)/θ(x)：力法解多余约束 + 精确分段积分（缺 E 时只解反力/内力）。"""
    ei_known = bool(geo.get("E") or spec.get("segments"))
    prof, ei_at = build_ei_profile(model, geo, spec, units)
    L, tol = model["L"], model["tol"]
    prim, red = _primary_split(model)
    mfac = units["force_to_n"] * units["len_to_m"]     # M_base -> N·m

    evs_p = list(model["events"]) + _primary_react_events(
        model, prim, model["events"], model["dists"])

    def m_of(evs, dists):
        return lambda x: internal_at(x, False, evs, dists, tol)[2] * mfac

    M_P = m_of(evs_p, model["dists"])

    # 多余约束的单位工况
    cases = []      # (label, x, kind, M_j, 该工况的反力事件)
    for s in red:
        ev = {"x": s["x"], "Fx": 0.0, "Fy": 1.0, "Mz": 0.0, "Mx": 0.0,
              "tag": "unit", "jump": True}
        evs_u = [ev] + _primary_react_events(model, prim, [ev], [])
        cases.append(("Ry@%g" % s["x"], s["x"], "Fy", m_of(evs_u, []), evs_u))
        if s["type"] == "fixed":
            ev2 = {"x": s["x"], "Fx": 0.0, "Fy": 0.0, "Mz": 1.0, "Mx": 0.0,
                   "tag": "unit", "jump": True}
            evs_u2 = [ev2] + _primary_react_events(model, prim, [ev2], [])
            cases.append(("Mz@%g" % s["x"], s["x"], "Mz", m_of(evs_u2, []), evs_u2))

    breaks = set(prof)
    for x in critical_xs(model):
        breaks.add(x)
    breaks = sorted(breaks)

    base_M = M_P
    base_at, _, _, _, _ = _march(base_M, ei_at, breaks, [])
    th_P = base_at
    # 每个单位工况的 v、θ 场
    case_fields = []
    for label, x0, kind, Mj, _evs in cases:
        at, _, _, _, _ = _march(Mj, ei_at, breaks, [])
        case_fields.append((label, x0, kind, at))

    supports = sorted(model["supports"], key=lambda s: s["x"])
    n_unk = len(cases) + 2
    rows, rhs = [], []
    for s in supports:
        xs = s["x"]
        vP, _ = th_P(xs)
        row = [f(xs)[0] for _, _, _, f in case_fields] + [1.0, xs]
        rows.append(row)
        rhs.append(-vP)
        if s["type"] == "fixed":
            _, tP = th_P(xs)
            row2 = [f(xs)[1] for _, _, _, f in case_fields] + [0.0, 1.0]
            rows.append(row2)
            rhs.append(-tP)
    A = np.array(rows, dtype=float)
    b = np.array(rhs, dtype=float)
    if A.shape[0] != n_unk or abs(np.linalg.det(A)) < 1e-14:
        X = np.linalg.lstsq(A, b, rcond=None)[0]
    else:
        X = np.linalg.solve(A, b)
    X_red = X[:len(cases)]
    v0, th0 = float(X[-2]), float(X[-1])

    def M_total(x):
        return M_P(x) + sum(X_red[i] * cases[i][3](x) for i in range(len(cases)))

    march, bs, th_k, vv_k, _ = _march(M_total, ei_at, breaks, [])

    def v_of(x):
        return march(x)[0] + v0 + th0 * x

    def th_of(x):
        return march(x)[1] + th0

    # 极值：分段密采样 + 三分细化（v 与 M 的极值点一般不同，分别给）
    step = 60
    cand = []
    for i in range(len(bs) - 1):
        a, b = bs[i], bs[i + 1]
        for k in range(step + 1):
            cand.append(a + (b - a) * k / float(step))
    vals = [(v_of(x), x) for x in cand]
    v_max, x_vmax = max(vals)
    v_min, x_vmin = min(vals)
    v_max, x_vmax = _refine(v_of, x_vmax, bs, True)
    v_min, x_vmin = _refine(v_of, x_vmin, bs, False)

    lbase = units["len_to_m"]
    station_out = {}
    for x in model["stations"]:
        station_out["%g" % x] = {"v": v_of(x) / lbase, "theta": th_of(x)}

    ei_out = []
    for i in range(len(bs) - 1):
        ei_out.append({"x0": bs[i], "x1": bs[i + 1],
                       "EI": ei_at(0.5 * (bs[i] + bs[i + 1]))})

    # 反力：主体系反力 + Σ X_j×(单位工况的全部反力)
    ev_all = list(evs_p)
    for i, c in enumerate(cases):
        for e in c[4]:
            ev_all.append({"x": e["x"], "Fx": 0.0,
                           "Fy": e["Fy"] * X_red[i],
                           "Mz": e["Mz"] * X_red[i],
                           "Mx": 0.0, "tag": "redundant", "jump": True})
    reactions_out = []
    for s in supports:
        ry = sum(e["Fy"] for e in ev_all if abs(e["x"] - s["x"]) <= tol)
        mz = sum(e["Mz"] for e in ev_all if abs(e["x"] - s["x"]) <= tol)
        rx = 0.0
        for r in (reactions or []):
            if abs(r.get("x", 0.0) - s["x"]) <= tol:
                rx = r.get("Rx", 0.0)
        reactions_out.append({"x": s["x"], "type": s["type"], "Rx": rx,
                              "Ry": ry, "Mz": mz})

    base = {
        "EI": ei_out,
        "indeterminate": bool(cases),
        "redundants": [{"case": c[0], "X": float(X_red[i])}
                       for i, c in enumerate(cases)],
        "reactions": reactions_out,
        "sign_convention": "v 向上为正（下挠为负），θ 逆时针为正（rad）；"
                           "M 下侧受拉为正；满足 EI·v''=M",
        "method": "力法（多余约束）+ 分段 Gauss 精确积分（EI 分段变化逐段积分）",
    }
    if ei_known:
        base.update({
            "available": True, "v_available": True,
            "v_max": v_max / lbase, "v_max_x": x_vmax,
            "v_min": v_min / lbase, "v_min_x": x_vmin,
            "v_abs_max": max(abs(v_max), abs(v_min)) / lbase,
            "v_abs_max_x": x_vmax if abs(v_max) >= abs(v_min) else x_vmin,
            "theta_A": th_of(0.0), "theta_B": th_of(L),
            "at": station_out,
        })
    else:
        # Z1.1 硬要求：缺 E 就明说变形不可算；但力法本身不依赖 EI（等截面下约掉），
        # 反力/内力照常给。
        base.update({
            "available": False, "v_available": False,
            "reason": "缺 section.E：挠度/转角不可算（反力与内力已由力法精确求解）",
            "at": {},
        })
    return base


def _refine(f, x0, bs, want_max):
    """在 x0 所在区间内用三分法细化极值点。"""
    i = min(max(bisect.bisect_right(bs, x0) - 1, 0), len(bs) - 2)
    a, b = bs[i], bs[i + 1]
    lo, hi = a, b
    for _ in range(200):
        if hi - lo <= 1e-14 * max(abs(lo), abs(hi), 1.0):
            break
        m1 = lo + (hi - lo) / 3.0
        m2 = hi - (hi - lo) / 3.0
        f1, f2 = f(m1), f(m2)
        if want_max:
            lo, hi = (m1, hi) if f1 < f2 else (lo, m2)
        else:
            lo, hi = (m1, hi) if f1 > f2 else (lo, m2)
    x = 0.5 * (lo + hi)
    return f(x), x


def _gj_profile(model, geo, spec, units):
    """扭转刚度 GJ(x)（SI：N·m²）；支持 segments 分段换直径。"""
    len_to_m = units["len_to_m"]
    segs = spec.get("segments")
    if not segs:
        Ip = geo.get("Ip")
        if Ip is None:
            return None
        return [0.0, model["L"]], (lambda x: Ip * len_to_m ** 4), None
    spans = []
    for i, s in enumerate(segs):
        if not isinstance(s, dict):
            raise SpecError("segments[%d] 必须为对象" % i)
        x0 = _fnum(s, "x0", "segments[%d]" % i)
        x1 = _fnum(s, "x1", "segments[%d]" % i)
        Ip = s.get("Ip")
        if Ip is None and isinstance(s.get("section"), dict):
            Ip = build_section(s["section"])["Ip"]
        if Ip is None:
            raise SpecError("segments[%d] 缺 Ip（或 section）：扭转角不可算" % i)
        spans.append((x0, x1, float(Ip) * len_to_m ** 4))
    spans.sort(key=lambda t: t[0])

    def ip_at(x):
        for x0, x1, v in spans:
            if x0 - 1e-12 <= x <= x1 + 1e-12:
                return v
        return spans[-1][2] if x > spans[-1][1] else spans[0][2]

    return sorted({0.0, model["L"]} | {t[0] for t in spans} | {t[1] for t in spans}), ip_at, spans


def shaft_twist(model, geo, spec, units, reactions):
    """阶梯轴扭转角 φ(x)=∫T/(GJ)dx（固定端必须在 x=0）。"""
    got = _gj_profile(model, geo, spec, units)
    if got[1] is None:
        return {"available": False,
                "reason": "非圆截面没有极惯性矩 Ip：φ=T·L/(G·Ip) 不适用",
                "induced_zero": True}
    breaks, ip_at, _ = got
    G = spec.get("G")
    if G is None and isinstance(spec.get("section"), dict):
        G = spec["section"].get("G")
    if G is None:
        E = geo.get("E")
        if E is None:
            return {"available": False,
                    "reason": "缺 E（或 G）：扭转角 φ=∫T/(GJ)dx 不可算",
                    "induced_zero": True}
        nu = 0.3
        if isinstance(spec.get("section"), dict) and spec["section"].get("nu") is not None:
            nu = float(spec["section"]["nu"])
        G = float(E) / (2.0 * (1.0 + nu))
    G = float(G) * units["stress_to_pa"]
    if G <= 0:
        raise SpecError("G 必须 > 0")
    fixed_x = [s["x"] for s in model["supports"] if s["type"] == "fixed"]
    if not fixed_x or min(fixed_x) > model["tol"]:
        raise SpecError("扭转角需要固定端在 x=0",
                        "当前固定支座位置 x=%s；φ 以固定端起算" % (fixed_x or "无"))
    tfac = units["force_to_n"] * units["len_to_m"]

    evs = make_event_list(model, reactions)

    def Tf(x):
        return internal_at(x, False, evs, model["dists"], model["tol"])[3] * tfac

    bs = sorted(set(breaks) | set(critical_xs(model)))
    th = [0.0]
    for k in range(len(bs) - 1):
        a, b = bs[k], bs[k + 1]
        th.append(th[-1] + _gauss(lambda s: Tf(s) / (G * ip_at(s)), a, b))

    def phi(x):
        i = min(max(bisect.bisect_right(bs, x) - 1, 0), len(bs) - 2)
        a = bs[i]
        return th[i] + _gauss(lambda s: Tf(s) / (G * ip_at(s)), a, x)

    at = {}
    for x in model["stations"]:
        at["%g" % x] = {"phi": phi(x)}
    if not at:
        at["%g" % model["L"]] = {"phi": phi(model["L"])}
    return {
        "available": True,
        "G": G,
        "GJ": [[bs[i], bs[i + 1], G * ip_at(0.5 * (bs[i] + bs[i + 1]))]
               for i in range(len(bs) - 1)],
        "phi_max": phi(model["L"]), "phi_max_x": model["L"],
        "at": at,
        "sign_convention": "φ 为右手螺旋绕 +x 的转角（rad），固定端 φ=0",
        "method": "φ(x)=∫T/(GJ)dx，GJ 分段逐段积分（阶梯轴逐段）",
    }


def _ea_profile(model, geo, spec, units):
    """轴向刚度 EA(x)（SI：N）；缺 E/A 时按等截面 EA=1 处理（只影响比例）。"""
    s_to_pa = units["stress_to_pa"]
    len_to_m = units["len_to_m"]
    segs = spec.get("segments")
    E = geo.get("E")
    A = geo.get("A")
    if not segs and E is not None and A is not None:
        return [0.0, model["L"]], (lambda x: float(E) * s_to_pa * A * len_to_m ** 2)
    if not segs:
        return [0.0, model["L"]], (lambda x: 1.0)
    spans = []
    for i, s in enumerate(segs):
        if not isinstance(s, dict):
            raise SpecError("segments[%d] 必须为对象" % i)
        x0 = _fnum(s, "x0", "segments[%d]" % i)
        x1 = _fnum(s, "x1", "segments[%d]" % i)
        e = s.get("E", E)
        a = s.get("A", A)
        if isinstance(s.get("section"), dict):
            g = build_section(s["section"])
            e = s.get("E", g.get("E"))
            a = s.get("A", g["A"])
        v = (float(e) * s_to_pa * float(a) * len_to_m ** 2) if (e and a) else 1.0
        spans.append((x0, x1, v))
    spans.sort(key=lambda t: t[0])

    def ea_at(x):
        for x0, x1, v in spans:
            if x0 - 1e-12 <= x <= x1 + 1e-12:
                return v
        return spans[-1][2] if x > spans[-1][1] else spans[0][2]

    return sorted({0.0, model["L"]} | {t[0] for t in spans}
                  | {t[1] for t in spans}), ea_at


def bar_deformation(model, geo, spec, units):
    """拉压杆：轴向超静定的力法 + 轴向位移 u(x)=∫N/(EA)dx。"""
    breaks0, ea_at = _ea_profile(model, geo, spec, units)
    tol, L = model["tol"], model["L"]
    fixed = sorted([s for s in model["supports"] if s["type"] == "fixed"],
                   key=lambda s: s["x"])
    if not fixed:
        return {"available": False,
                "reason": "没有固定端：轴向位移以固定端起算，u 不可定",
                "induced_zero": True}
    prim = [fixed[0]]
    red = [s for s in model["supports"] if s is not fixed[0]]

    def n_of(evs, dists):
        return lambda x: internal_at(x, False, evs, dists, tol)[0]

    def primary_rx(events, dists):
        fx = sum(e["Fx"] for e in events)
        for d in dists:
            if d["dir"] == "axial":
                fx += _dist_resultant(d)[0]
        return -fx

    evs_p = list(model["events"])
    evs_p.append({"x": prim[0]["x"], "Fx": primary_rx(model["events"], model["dists"]),
                  "Fy": 0.0, "Mz": 0.0, "Mx": 0.0, "tag": "primary", "jump": True})
    N_P = n_of(evs_p, model["dists"])

    cases = []
    for s in red:
        ev = {"x": s["x"], "Fx": 1.0, "Fy": 0.0, "Mz": 0.0, "Mx": 0.0,
              "tag": "unit", "jump": True}
        evs_u = [ev, {"x": prim[0]["x"], "Fx": -1.0, "Fy": 0.0, "Mz": 0.0,
                      "Mx": 0.0, "tag": "primary", "jump": True}]
        cases.append(("Rx@%g" % s["x"], evs_u, n_of(evs_u, [])))

    breaks = sorted(set(breaks0) | set(critical_xs(model)))
    n_red = len(cases)
    A = np.zeros((n_red, n_red))
    b = np.zeros(n_red)
    # Δ_iP 与 δ_ij 分段积分
    for i in range(n_red):
        s = 0.0
        for k in range(len(breaks) - 1):
            s += _gauss(lambda x: cases[i][2](x) * N_P(x) / ea_at(x),
                        breaks[k], breaks[k + 1])
        b[i] = -s
        for j in range(n_red):
            acc = 0.0
            for k in range(len(breaks) - 1):
                acc += _gauss(lambda x: cases[i][2](x) * cases[j][2](x) / ea_at(x),
                              breaks[k], breaks[k + 1])
            A[i, j] = acc
    X = np.linalg.solve(A, b) if n_red else np.zeros(0)

    def N_total(x):
        return N_P(x) + sum(X[i] * cases[i][2](x) for i in range(n_red))

    us = [0.0]
    for k in range(len(breaks) - 1):
        us.append(us[-1] + _gauss(lambda x: N_total(x) / ea_at(x),
                                  breaks[k], breaks[k + 1]))

    def u_of(x):
        i = min(max(bisect.bisect_right(breaks, x) - 1, 0), len(breaks) - 2)
        return us[i] + _gauss(lambda s: N_total(s) / ea_at(s), breaks[i], x)

    # 反力：主体系反力 + Σ X_j×(单位工况的全部反力事件)
    ev_all = list(evs_p)
    for i, c in enumerate(cases):
        for e in c[1]:
            ev_all.append({"x": e["x"], "Fx": e["Fx"] * X[i], "Fy": 0.0,
                           "Mz": 0.0, "Mx": 0.0, "tag": "redundant",
                           "jump": True})
    reactions_out = []
    for s in sorted(model["supports"], key=lambda s: s["x"]):
        rx = sum(e["Fx"] for e in ev_all if abs(e["x"] - s["x"]) <= tol)
        reactions_out.append({"x": s["x"], "type": s["type"],
                              "Rx": float(rx) if s["type"] == "fixed" else 0.0,
                              "Ry": 0.0, "Mz": 0.0})
    at = {"%g" % x: {"u": u_of(x)} for x in model["stations"]}
    ea_known = bool((geo.get("E") and geo.get("A")) or spec.get("segments"))
    out = {
        "available": True,
        "u_available": ea_known,
        "u_max": u_of(L), "u_max_x": L,
        "N_max": N_total(L), "at": at,
        "indeterminate": bool(n_red),
        "redundants": [{"case": c[0], "X": float(X[i])} for i, c in enumerate(cases)],
        "reactions": reactions_out,
        "sign_convention": "u 沿 +x 为正；N 拉为正",
        "method": "轴向力法（Σ n_i n_j/EA、Σ n_i N_P/EA 分段 Gauss）+ u(x)=∫N/(EA)dx",
    }
    if not ea_known:
        out["u_note"] = "缺 E/A：轴力与反力已精确求解；u 按 EA=1 归一（只看比例）"
    return out


def _resolve_member_props(m, where, units, kind=None):
    """杆件的 EA / EI（base 单位：kN、kN·m²）。

    v3.3.1：`kind` 用于区分桁架与刚架。桁架杆件只有轴力，EI 对解毫无影响，
    允许缺省并用占位值；**刚架的位移与弯矩分配都依赖 EI，缺省必须报错**——
    前一版把占位逻辑放进这个共用函数，导致刚架缺 EI 时位移错 26–30 倍且静默。
    """
    EA = m.get("EA")
    EI = m.get("EI")
    E = m.get("E")
    I = m.get("I")
    A = m.get("A")
    sec = m.get("section")
    if isinstance(sec, dict):
        g = build_section(sec)
        if E is None:
            E = g.get("E")
        if A is None:
            A = g["A"]
        if I is None:
            I = g["Iy"]
    fscale = units["force_to_n"]
    lscale = units["len_to_m"]
    st = units["stress_to_pa"]          # section.E / member E 按 units.stress 解释
    if EA is None:
        if E is None or A is None:
            raise SpecError("%s 缺 EA（或 E 与 A）" % where)
        EA = float(E) * st * float(A) * lscale ** 2 / fscale
    if EI is None:
        if E is None or I is None:
            if kind == "truss":
                # 桁架：只有轴力，EI 与解无关；占位只为让共用刚度矩阵能组装。
                EI = float(EA) * 0.01
            else:
                raise SpecError(
                    "%s 缺 EI（或 E 与 I）；刚架/框架的位移与弯矩分配都依赖 EI，"
                    "不能用占位值，请补 EI 或用 E 与 I（或 section）表达" % where)
        else:
            EI = float(E) * st * float(I) * lscale ** 4 / fscale
    if float(EA) <= 0:
        raise SpecError("%s 的 EA 必须 > 0" % where)
    if float(EI) < 0:
        raise SpecError("%s 的 EI 不能为负" % where)
    return float(EA), float(EI)


def analyze_nodal(spec, units):
    """桁架 / 刚架的统一入口。"""
    import stiffness
    kind = spec.get("kind")
    nodes = spec.get("nodes")
    if not isinstance(nodes, list) or len(nodes) < 2:
        raise SpecError("nodes 必须是至少 2 个节点的数组")
    for i, n in enumerate(nodes):
        if not isinstance(n, dict) or n.get("name") is None:
            raise SpecError("nodes[%d] 必须是含 name/x/y 的对象" % i)
        _fnum(n, "x", "nodes[%d]" % i)
        _fnum(n, "y", "nodes[%d]" % i)
    members_raw = spec.get("members")
    if not isinstance(members_raw, list) or not members_raw:
        raise SpecError("members 必须是非空数组")
    members = []
    _placeholder_members = []
    for i, m in enumerate(members_raw):
        if not isinstance(m, dict):
            raise SpecError("members[%d] 必须为对象" % i)
        _has_ei = m.get("EI") is not None or (
            m.get("E") is not None and (m.get("I") is not None or m.get("section") is not None))
        EA, EI = _resolve_member_props(m, "members[%d]" % i, units, kind=kind)
        if kind == "truss" and not _has_ei:
            _placeholder_members.append(m.get("name") or "M%d" % (i + 1))
        members.append({"name": m.get("name") or "M%d" % (i + 1),
                        "a": m.get("a"), "b": m.get("b"), "EA": EA, "EI": EI})
    supports = spec.get("supports") or []
    loads = spec.get("loads") or []
    try:
        if kind == "truss":
            res = stiffness.plane_truss(nodes, members, supports, loads)
        else:
            res = stiffness.plane_frame(nodes, members, supports, loads,
                                        spec.get("member_udl"))
    except stiffness.StiffnessError as exc:
        raise SpecError(exc.msg, exc.detail)
    # v3.3.0：桁架/刚架原来 checks 恒为空（梁有 8 项独立校核，桁架一项都没有）。
    # 补三条全局平衡校核——这是"数值算对了没有"最直接的证据。
    checks = []
    try:
        _rx = sum(float(r.get("Fx") or 0) for r in res.get("reactions") or [])
        _ry = sum(float(r.get("Fy") or 0) for r in res.get("reactions") or [])
        _lx = sum(float(l.get("Fx") or 0) for l in loads if isinstance(l, dict))
        _ly = sum(float(l.get("Fy") or 0) for l in loads if isinstance(l, dict))
        _scale = max(1.0, abs(_lx) + abs(_ly) + abs(_rx) + abs(_ry))
        _ex = abs(_rx + _lx) / _scale
        _ey = abs(_ry + _ly) / _scale
        checks.append({"name": "ΣFx=0（支座反力 + 外载）", "pass": _ex < 1e-6,
                       "expected": 0.0, "actual": round(_rx + _lx, 12),
                       "rel_error": _ex})
        checks.append({"name": "ΣFy=0（支座反力 + 外载）", "pass": _ey < 1e-6,
                       "expected": 0.0, "actual": round(_ry + _ly, 12),
                       "rel_error": _ey})
        # 节点位移残差（刚度方程 K·u = F 的回代）
        _res = res.get("residual")
        if isinstance(_res, (int, float)):
            checks.append({"name": "刚度方程残差 ‖K·u−F‖/‖F‖", "pass": float(_res) < 1e-6,
                           "expected": 0.0, "actual": float(_res),
                           "rel_error": float(_res)})
    except Exception as exc:  # noqa: BLE001 —— 校核失败不能拖垮主解
        checks.append({"name": "平衡校核", "pass": False, "note": "校核计算异常：%s" % exc})

    res["ok"] = True
    res["kind"] = kind
    res["checks"] = checks
    if _placeholder_members:
        # 如实告知：桁架缺 EI 时用了占位值（不写成注释，写成 warnings）
        res.setdefault("warnings", [])
        res["warnings"].append(
            "桁架杆件 %s 未给 EI，已按 EA×0.01 占位；"
            "桁架只算轴力，EI 不影响内力/反力/位移（仅用于组装共用刚度矩阵）"
            % "、".join(sorted(set(_placeholder_members))))
    res["units"] = units["declared"]
    res["conventions"] = {
        "N": "拉为正（轴力）",
        "M": "杆端弯矩逆时针为正（左端）/ 顺时针为正（右端），沿杆线性叠加",
        "ux": "沿 +x 为正", "uy": "沿 +y 为正", "rz": "逆时针为正（rad）",
        "node": "坐标为整体坐标（x 右、y 上）",
    }
    return res


# ---------------------------------------------------------------------
# warnings
# ---------------------------------------------------------------------

_YIELD = {"Q235": 235.0, "Q355": 355.0, "Q345": 345.0, "Q390": 390.0, "Q420": 420.0}


def build_warnings(model, geo, stresses, units, extra):
    warns = list(extra)
    warns.extend(units["warnings"])
    # 本工具**不做任何变形计算**（挠度/转角/变形协调一律没有），E 只被记录、不参与运算。
    # 变形层已补齐（v1.7.9 Z1）：给 E 就能算挠度/转角/扭转角；缺 E 明说不可算。
    if geo.get("E") is None:
        warns.append(
            "缺 section.E：本期只出反力/内力/应力，挠度与转角不可算"
            "（变形需要 E 与截面惯性矩）。")
    if geo["Ip"] is None:
        warns.append("非圆截面：Ip/Wp 不适用，已返回 null（扭转切应力需查表或数值方法）")
    if geo["shape"] == "tube":
        warns.append("管截面 τmax 采用 τ=Q·Sy/(Iy·t) 近似（未考虑壁厚剪切修正）")

    smax = stresses.get("sigma_max")
    if smax is not None:
        if 0.001 <= smax <= 1.0 or smax > 5000.0:
            warns.append("量级可疑：|σmax|=%.4g，请确认单位是否为 N·mm/MPa 一致体系" % smax)
        mat = (geo.get("material") or "").upper().replace(" ", "")
        for name, fy in _YIELD.items():
            if name in mat and smax > fy:
                warns.append("材料 %s 屈服强度约 %g MPa，|σmax|=%.3g 已超屈服，"
                             "弹性解不再适用（需弹塑性分析）" % (name, fy, smax))
                break
    return warns


# ---------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------

def _load_sums(model):
    """外载荷合力与量级（力法分支补 solve 字典用，口径同 solve_reactions）。"""
    L = model["L"]
    Fx_l = sum(e["Fx"] for e in model["events"])
    Fy_l = sum(e["Fy"] for e in model["events"])
    M0_l = sum(e["Mz"] + e["x"] * e["Fy"] for e in model["events"])
    Mx_l = sum(e["Mx"] for e in model["events"])
    load_scale = 0.0
    for e in model["events"]:
        load_scale += (abs(e["Fx"]) + abs(e["Fy"])
                       + abs(e["Mz"]) / max(L, 1.0) + abs(e["Mx"]) / max(L, 1.0))
    for d in model["dists"]:
        F, tq = _dist_resultant(d)
        load_scale += abs(F) + abs(tq) / max(L, 1.0)
        if d["dir"] == "axial":
            Fx_l += F
        else:
            Fy_l += F
            M0_l += tq
    return {"Fx_l": Fx_l, "Fy_l": Fy_l, "M0_l": M0_l, "Mx_l": Mx_l}, max(load_scale, 1e-12)


def analyze(spec):
    if isinstance(spec, dict) and spec.get("kind") in ("truss", "frame"):
        return analyze_nodal(spec, resolve_units(spec.get("units")))
    model = build_model(spec)
    geo = build_section(spec.get("section"))
    units = model["units"]

    warnings = []
    warnings.extend(geo.get("unit_notes") or [])   # F3：截面单位量级哨兵

    # 输出 channels：按 kind 的主通道 + 任何非零通道
    raw_solve = solve_reactions(model, geo)
    solved_by = "statics"
    deform = None
    if model["kind"] == "beam":
        deform = beam_deformation(
            model, geo, spec, units,
            raw_solve.get("reactions") if raw_solve.get("determinate") else None)
    elif model["kind"] == "shaft" and raw_solve.get("determinate"):
        deform = shaft_twist(model, geo, spec, units,
                             raw_solve.get("reactions") or [])
    elif model["kind"] == "bar":
        deform = bar_deformation(model, geo, spec, units)
    solve = raw_solve
    if (not raw_solve.get("determinate")) and deform and deform.get("reactions"):
        sums, load_scale = _load_sums(model)
        solve = {"determinate": True,
                 "reactions": deform["reactions"],
                 "total_unknowns": raw_solve.get("total_unknowns", 0),
                 "n_eq": raw_solve.get("n_eq", 0),
                 "resid_rel": 0.0,
                 "sums": sums,
                 "load_scale": load_scale,
                 "torsion_active": False}
        solved_by = "force_method"

    conventions = {
        "N": "拉为正",
        "Q": "顺时针为正",
        "M": "下侧受拉为正",
        "T": "右手螺旋+x为正",
        "x": "自构件左端量起，单位同 units.length",
        "point_force": "沿 dir 的分量：transverse 向上为正，axial 沿 +x 为正",
        "distributed": "q 为集度(力/长度)，向上为正，沿 x 线性",
        "point_moment": "逆时针为正",
        "point_torque": "右手螺旋沿 +x 为正",
        "support": "Rx 沿+x，Ry 向上，Mz 逆时针，Mx 右手螺旋+x",
        "sigma": "σ=N/A+M·y/Iy，y 自中性轴向上为正，拉应力为正",
        "M_definition": "M=Σ_{a<x}[(x-a)·Fy-Mz]，满足 dM/dx=Q",
    }

    sec_out = {
        "shape": geo["shape"], "params": geo["params"],
        "A": geo["A"], "Iy": geo["Iy"], "W": geo["W"], "Sy": geo["Sy"],
        "Ip": geo["Ip"], "Wp": geo["Wp"],
        "ymax": geo["ymax"], "tau_max_coeff": geo["tau_max_coeff"],
        "E": geo["E"], "material": geo["material"],
        "units": units["declared"],
    }

    if not solve["determinate"]:
        checks = geometric_checks(geo)
        n_u, n_e = solve["total_unknowns"], solve["n_eq"]
        checks.append({
            "name": "静定判定（未知反力数 ≤ 平衡方程数）",
            "expected": float(n_e), "actual": float(n_u),
            "rel_error": (n_u - n_e) / float(n_e), "pass": False,
            "note": "未知反力 %d > 方程 %d，本轮只有梁走力法；该模型仍不求解" % (n_u, n_e),
        })
        warnings.append("静不定：未求解反力与内力，仅给出截面几何与可核验的几何 checks")
        if geo["Ip"] is None:
            warnings.append("非圆截面：Ip/Wp 不适用，已返回 null（扭转切应力需查表或数值方法）")
        return {
            "ok": True,
            "kind": model["kind"],
            "determinate": False,
            "solved_by": solved_by,
            "unsupported": solve["unsupported"],
            "conventions": conventions,
            "units": units["declared"],
            "reactions": [],
            "section": sec_out,
            "diagrams": {},
            "extrema": {},
            "stresses": {},
            "deformation": deform,
            "checks": checks,
            "warnings": warnings,
        }

    evs = make_event_list(model, solve["reactions"])
    diagrams_all = build_diagrams(model, evs)

    primary = {"bar": ["N"], "beam": ["N", "Q", "M"], "shaft": ["T"]}[model["kind"]]
    scale = max([abs(p["value"]) for ch in diagrams_all for p in diagrams_all[ch]] + [1e-12])
    channels = list(primary)
    for ch in ("N", "Q", "M", "T"):
        if ch not in channels:
            if any(abs(p["value"]) > 1e-12 * scale for p in diagrams_all[ch]):
                channels.append(ch)
    channels = [c for c in ("N", "Q", "M", "T") if c in channels]

    diagrams = {ch: diagrams_all[ch] for ch in channels}

    extrema_all = compute_extrema(model, evs, diagrams_all)
    qzero = extrema_all.pop("_q_zero_x", [])
    extrema = {ch: extrema_all[ch] for ch in channels if ch in extrema_all}

    stresses = compute_stresses(geo, diagrams_all, extrema_all, units)
    checks = build_checks(model, geo, solve, evs, diagrams_all, extrema_all)

    extra_warn = []
    if qzero:
        extra_warn.append("M 极值已按 Q 变号位置（Q=0）求解：x=%s"
                          % ", ".join("%.6g" % v for v in qzero[:8]))
    warnings = build_warnings(model, geo, stresses, units, warnings + extra_warn)

    return {
        "ok": True,
        "kind": model["kind"],
        "determinate": bool(raw_solve.get("determinate")),
        "solved_by": solved_by,
        "static_indeterminacy": (0 if raw_solve.get("determinate")
                                 else max(0, raw_solve.get("total_unknowns", 0)
                                          - raw_solve.get("n_eq", 0))),
        "conventions": conventions,
        "units": units["declared"],
        "reactions": solve["reactions"],
        "section": sec_out,
        "diagrams": diagrams,
        "extrema": extrema,
        "stresses": stresses,
        "deformation": deform,
        "checks": checks,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------

def parse_args(argv):
    spec_file = None
    spec_json = None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "--spec":
            if i + 1 >= len(argv):
                raise SpecError("--spec 缺少文件路径")
            spec_file = argv[i + 1]
            i += 2
        elif a == "--spec-json":
            if i + 1 >= len(argv):
                raise SpecError("--spec-json 缺少 JSON 参数")
            spec_json = argv[i + 1]
            i += 2
        elif a in ("-h", "--help"):
            raise SpecError("用法：analyze.py --spec <spec.json> | --spec-json '<json>'")
        else:
            raise SpecError("未知命令行参数 %r" % a,
                            "用法：analyze.py --spec <spec.json> | --spec-json '<json>'")
    if spec_file is None and spec_json is None:
        raise SpecError("必须提供 --spec 或 --spec-json")
    if spec_file is not None and spec_json is not None:
        raise SpecError("--spec 与 --spec-json 只能二选一")
    return spec_file, spec_json


def load_spec(spec_file, spec_json):
    if spec_json is not None:
        txt = spec_json
    else:
        if not os.path.isfile(spec_file):
            raise SpecError("找不到 spec 文件：%s" % spec_file)
        try:
            with open(spec_file, "r", encoding="utf-8-sig") as fh:
                txt = fh.read()
        except OSError as exc:
            raise SpecError("无法读取 spec 文件：%s" % spec_file, str(exc))
    try:
        return json.loads(txt)
    except Exception as exc:
        raise SpecError("spec JSON 解析失败", str(exc))


def main(argv):
    try:
        spec_file, spec_json = parse_args(argv)
        spec = load_spec(spec_file, spec_json)
        result = analyze(spec)
        sys.stdout.write(json.dumps(_clean_obj(result), ensure_ascii=False) + "\n")
        return 0
    except SpecError as exc:
        out = {"ok": False, "error": exc.msg}
        if exc.detail:
            out["detail"] = exc.detail
        sys.stdout.write(json.dumps(_clean_obj(out), ensure_ascii=False) + "\n")
        return 1
    except Exception as exc:  # 兜底：绝不泄漏 traceback 到 stdout
        import traceback
        sys.stderr.write(traceback.format_exc())
        out = {"ok": False, "error": "内部错误：%s" % type(exc).__name__, "detail": str(exc)}
        sys.stdout.write(json.dumps(_clean_obj(out), ensure_ascii=False) + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))