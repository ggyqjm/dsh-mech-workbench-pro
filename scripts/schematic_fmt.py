#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2：图面数值格式（全项目唯一实现）。

规则（§3 单位）：
  - 数值与单位之间必有一个半角空格：「12 V」「8 mA」「4.7 kΩ」。
  - 词头与单位是一个 token，不拆开（mA/mV/kΩ/μF）；词头只出现在单位上，不粘在数字后。
  - 显示量级取 3 位有效数字；四舍五入后进位到 1000 必须升一级词头
    （1000.0 → "1 k"，999.6 → "1 k"，0.999 → "999 m"）。
  - 0 不带词头；非有限值不静默（抛 ValueError，由调用方转成可读错误）。

v1.7.1 B 新增：parse_value（字符串 "1k"/"4.7uF" → float），纯 Python 无 mpl 依赖，
供 schematic_v2 解析 value 用——schematic_v2 不许 import schematic.py（后者顶层硬
import matplotlib，circuitikz 通道需要跑在无 matplotlib 的 3.12 上）。
"""

import math
import re

PREFIX = {-15: "f", -12: "p", -9: "n", -6: "μ", -3: "m", 0: "", 3: "k", 6: "M",
          9: "G", 12: "T"}

# 反向解析：词头字母（大小写混）→ 倍数
_SIPARSE_PREFIX = {"T": 1e12, "G": 1e9, "M": 1e6, "k": 1e3, "K": 1e3, "m": 1e-3,
                   "u": 1e-6, "μ": 1e-6, "n": 1e-9, "p": 1e-12, "f": 1e-15}
_SIPARSE_VALUE_RE = re.compile(
    r"^\s*(-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\s*([TGMkKmuμnpf])?"
    r"\s*(Ω|ohm|欧|V|伏|A|安|F|法|H|亨|s|S)?\s*$")


def _mantissa(value, exponent):
    text = "%.3g" % (value / (10.0 ** exponent))
    if "." in text and "e" not in text and "E" not in text:
        text = text.rstrip("0").rstrip(".")
    return text


def fmt_si(value, unit=""):
    """工程计数显示；unit 为空时只输出带词头的数值（如 "1 k"）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("fmt_si 需要数字，收到 %r" % (value,))
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("fmt_si 不接受非有限值：%r" % (value,))
    if value == 0:
        return "0" + ((" " + unit) if unit else "")
    exponent = int(math.floor(math.log10(abs(value)) / 3.0) * 3)
    exponent = max(-15, min(12, exponent))
    text = _mantissa(value, exponent)
    try:
        numeric = float(text)
    except ValueError:
        numeric = value / (10.0 ** exponent)
    if abs(numeric) >= 1000 and exponent < 12:
        exponent += 3
        text = _mantissa(value, exponent)
    elif abs(numeric) < 1 and exponent > -15:
        exponent -= 3
        text = _mantissa(value, exponent)
    prefix = PREFIX[exponent]
    if unit:
        return "%s %s%s" % (text, prefix, unit)
    return text + ((" " + prefix) if prefix else "")


def fmt_voltage(value):
    return fmt_si(value, "V")


def fmt_current(value):
    """电流一律以 A 为基准、按量级选词头：0.000008 → "8 μA"。"""
    return fmt_si(value, "A")


# ---------------------------------------------------------------------------
# 反向解析（字符串 → float）——v1.7.1 B：schematic_v2 需要这个但不许 import
# schematic.py（后者顶层硬 import matplotlib）。
# ---------------------------------------------------------------------------

def parse_value(raw, what):
    """数字或 "1k"/"4.7uF"/"10mV" 形式的字符串 → float。非法抛 ValueError。

    what: 出错时的上下文描述，如 "R1 的 value"。
    """
    if raw is None:
        raise ValueError("%s 缺少 value（数值或 \"1k\"/\"4.7u\" 这类带词头字符串）" % what)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
    elif isinstance(raw, str):
        matched = _SIPARSE_VALUE_RE.match(raw)
        if not matched:
            raise ValueError("%s 的 value=%r 看不懂：请给数字或 数字+SI词头(+单位) "
                             "（如 1000、\"1k\"、\"4.7u\"、\"10mV\"；注意 m=毫、M=兆）"
                             % (what, raw))
        value = float(matched.group(1)) * _SIPARSE_PREFIX.get(matched.group(2) or "", 1.0)
    else:
        raise ValueError("%s 的 value 类型应是数字或字符串，收到 %r" % (what, raw))
    if not math.isfinite(value):
        raise ValueError("%s 的 value 不是有限数" % what)
    return value
