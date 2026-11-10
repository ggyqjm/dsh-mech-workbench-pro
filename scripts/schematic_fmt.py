#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B2：图面数值格式（全项目唯一实现）。

规则（§3 单位）：
  - 数值与单位之间必有一个半角空格：「12 V」「8 mA」「4.7 kΩ」。
  - 词头与单位是一个 token，不拆开（mA/mV/kΩ/μF）；词头只出现在单位上，不粘在数字后。
  - 显示量级取 3 位有效数字；四舍五入后进位到 1000 必须升一级词头
    （1000.0 → "1 k"，999.6 → "1 k"，0.999 → "999 m"）。
  - 0 不带词头；非有限值不静默（抛 ValueError，由调用方转成可读错误）。
"""

import math

PREFIX = {-15: "f", -12: "p", -9: "n", -6: "μ", -3: "m", 0: "", 3: "k", 6: "M",
          9: "G", 12: "T"}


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
