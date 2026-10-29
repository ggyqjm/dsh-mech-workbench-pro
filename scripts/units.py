# -*- coding: utf-8 -*-
"""轻量单位换算 + 量级哨兵（M1-B，配合 scripts/symbolic.py 的 evaluate 使用）。

设计边界（路线书 docs/课程覆盖与强化路线.md M1 第 2 条）
--------------------------------------------------------
* 只做**换算 + 量级校验**；不做符号量纲系统（sympy units 全量接入会把简单题搞崩）。
* 哨兵窗口按"半导体器件/工艺场景"的常见量级设——路线书示例：耗尽层宽度算出 43 m，
  显然是 nm/m 混淆。超出窗口 **3 个数量级**才告警；只写 warnings、不改数值、不判失败。
* 窗口是启发式：力学等其它场景请**不要**传 unit_in/unit_out（不传就完全不启用，
  evaluate 的既有行为零变化）。
* 单位不区分大小写；µ/μ 等同 u，Ω/ω 等同 ohm。"f" 刻意不设（法拉/飞米歧义），法拉写 farad。

单位表：unit → (换算到 SI 的因子, 维度)。能量因子与 constants.PHYS["q"] 同源，避免两处维护。
"""

import math

from constants import PHYS

# unit -> (factor_to_SI, dimension)
UNITS = {
    # 长度 → m
    "nm": (1e-9, "length"), "um": (1e-6, "length"), "mm": (1e-3, "length"),
    "cm": (1e-2, "length"), "m": (1.0, "length"),
    # 能量 → J
    "mev": (PHYS["q"] * 1e-3, "energy"), "ev": (PHYS["q"], "energy"), "j": (1.0, "energy"),
    # 时间 → s
    "fs": (1e-15, "time"), "ps": (1e-12, "time"), "ns": (1e-9, "time"),
    "us": (1e-6, "time"), "ms": (1e-3, "time"), "s": (1.0, "time"),
    # 频率 → Hz
    "hz": (1.0, "freq"), "khz": (1e3, "freq"), "mhz": (1e6, "freq"), "ghz": (1e9, "freq"),
    # 电压 → V
    "uv": (1e-6, "voltage"), "mv": (1e-3, "voltage"), "v": (1.0, "voltage"), "kv": (1e3, "voltage"),
    # 电流 → A
    "na": (1e-9, "current"), "ua": (1e-6, "current"), "ma": (1e-3, "current"), "a": (1.0, "current"),
    # 电阻 → Ω
    "ohm": (1.0, "resistance"), "kohm": (1e3, "resistance"),
    "megohm": (1e6, "resistance"), "gohm": (1e9, "resistance"),
    # 电容 → F（"f" 歧义，不设）
    "ff": (1e-15, "capacitance"), "pf": (1e-12, "capacitance"), "nf": (1e-9, "capacitance"),
    "uf": (1e-6, "capacitance"), "farad": (1.0, "capacitance"),
    # 载流子/掺杂浓度 → m^-3（cm^-3 ×1e6）
    "cm-3": (1e6, "conc"), "cm^-3": (1e6, "conc"), "m-3": (1.0, "conc"), "m^-3": (1.0, "conc"),
}

SI_NAME = {
    "length": "m", "energy": "J", "time": "s", "freq": "Hz", "voltage": "V",
    "current": "A", "resistance": "ohm", "capacitance": "F", "conc": "m^-3",
}

DIM_ZH = {
    "length": "长度", "energy": "能量", "time": "时间", "freq": "频率",
    "voltage": "电压", "current": "电流", "resistance": "电阻",
    "capacitance": "电容", "conc": "浓度",
}

# 每个维度的"常见量级窗"（SI 单位）；超出 ×1000 才告警（3 个数量级，路线书口径）。
# 依据：半导体器件/工艺教材的典型工作范围（Sze PSoD 3e Ch.1~Ch.12 的常见参数量级）。
WINDOWS = {
    "length": (1e-10, 1e-2),        # 0.1 nm ~ 1 cm（器件/工艺尺度）
    "energy": (1.6e-22, 1.6e-15),   # 1 meV ~ 10 keV
    "time": (1e-15, 1e2),           # fs ~ 百秒
    "freq": (1.0, 1e12),            # Hz ~ THz
    "voltage": (1e-6, 1e4),         # µV ~ 10 kV
    "current": (1e-15, 1e2),        # fA ~ 百 A
    "resistance": (1e-3, 1e12),     # mΩ ~ TΩ
    "capacitance": (1e-18, 1e-3),   # aF ~ mF
    "conc": (1e11, 1e29),           # 1e5 ~ 1e23 cm^-3（m^-3）
}

_GROUPS_HINT = ("长度 nm/um/mm/cm/m；能量 mev/ev/j；时间 fs/ps/ns/us/ms/s；"
                "频率 hz/khz/mhz/ghz；电压 uv/mv/v/kv；电流 na/ua/ma/a；"
                "电阻 ohm/kohm/megohm/gohm；电容 ff/pf/nf/uf/farad；浓度 cm^-3/m^-3")


def _normalize(name):
    return (str(name).strip().lower()
            .replace("µ", "u").replace("μ", "u")
            .replace("Ω", "ohm").replace("ω", "ohm"))


def lookup(name):
    """返回归一化后的单位键；不认识就给可读错误（列出全部可用单位）。"""
    if name is None:
        return None
    key = _normalize(name)
    if key in UNITS:
        return key
    raise ValueError("不认识的单位 %r。可用单位：%s" % (name, _GROUPS_HINT))


def convert(value, unit_in, unit_out):
    """把 value（按 unit_in 理解）换算到 SI，再换到 unit_out。

    返回 {"raw","si","out","in_name","out_name","dim"}；维度不匹配/单位不认识
    时 raise ValueError（调用方转成 SpecError）。
    """
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("单位换算需要有限数值，当前 %r" % (value,))
    in_key = lookup(unit_in) if unit_in is not None else None
    out_key = lookup(unit_out) if unit_out is not None else None
    f_in, dim_in = UNITS[in_key] if in_key else (1.0, None)
    f_out, dim_out = UNITS[out_key] if out_key else (1.0, None)
    if dim_in and dim_out and dim_in != dim_out:
        raise ValueError("单位维度不匹配：%s 是%s，%s 是%s——这样换算没有物理意义"
                         % (unit_in, DIM_ZH[dim_in], unit_out, DIM_ZH[dim_out]))
    si = value * f_in
    dim = dim_in or dim_out
    out = si / f_out
    out_name = out_key if out_key else (SI_NAME.get(dim) if dim else "")
    return {"raw": value, "si": si, "out": out,
            "in_name": in_key or "", "out_name": out_name, "dim": dim}


def sentinel(si, dim, out_value=None, out_name=""):
    """量级哨兵：SI 值超出所在维度常见窗口 3 个数量级 → 返回人话警告，否则 None。"""
    if dim is None:
        return None
    window = WINDOWS.get(dim)
    if not window:
        return None
    lo, hi = window
    value = abs(float(si))
    if value == 0.0 or not math.isfinite(value):
        return None
    if value > hi * 1000.0 or value < lo / 1000.0:
        shown = out_value if out_value is not None else si
        si_name = SI_NAME.get(dim, "")
        return ("量级哨兵：结果 %.6g %s（SI %.4g %s）超出%s类常见量级窗 [%g, %g] %s 达 3 个数量级以上"
                "——常见原因是单位前缀混了（如 nm/m、um/mm、cm^-3/m^-3）。本警告不改变数值。"
                % (shown, out_name or si_name, si, si_name,
                   DIM_ZH.get(dim, dim), lo, hi, si_name))
    return None
