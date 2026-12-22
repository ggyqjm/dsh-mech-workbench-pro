#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""高引脚数 MSI 功能块的教材式符号重绘。

这些符号原先来自旧画笔：内部同时印引脚名和功能名，且块体过矮，
8 路输入/输出的引线在块边挤成一团。这里统一改为“干净矩形 + 中央
功能名 + 足够高的引脚间距”，引脚名由外部网络/端口标注承担。
"""
from __future__ import annotations

from .extras import _box_symbol


def _tall(kind, w, h, pins, label, desc, label_size=0.62):
    return _box_symbol(kind, "logic", w, h, pins, label, desc, label_size=label_size)


def build_msi_overrides():
    out = {}
    # 3-8 译码器：8 路输出按 0.75 间距纵向展开，引脚与右侧端口横向对齐
    pins = [("a0", "left", 0.45, "input"), ("a1", "left", 0.0, "input"),
            ("a2", "left", -0.45, "input")]
    pins += [("y%d" % i, "right", 0.90 - 1.80 * i / 7.0, "output") for i in range(8)]
    out["DECODER_3_8"] = _tall("DECODER_3_8", 0.72, 3.89, pins, "3-8", "三线八线译码器")

    # 8-3 编码器
    pins = [("i%d" % i, "left", 0.90 - 1.80 * i / 7.0, "input") for i in range(8)]
    pins += [("y%d" % i, "right", 0.35 - 0.35 * i, "output") for i in range(3)]
    out["ENCODER_8_3"] = _tall("ENCODER_8_3", 0.72, 3.89, pins, "8-3", "八线三线编码器")

    # 8 选 1 / 1 路 8 分配
    pins = [("d%d" % i, "left", 0.90 - 1.80 * i / 7.0, "input") for i in range(8)]
    pins += [("s0", "bottom", -0.90, "input"), ("s1", "bottom", 0.0, "input"),
             ("s2", "bottom", 0.90, "input"), ("y", "right", 0.0, "output")]
    out["MUX8"] = _tall("MUX8", 1.30, 3.89, pins, "MUX8", "八选一多路器")

    pins = [("y%d" % i, "right", 0.90 - 1.80 * i / 7.0, "output") for i in range(8)]
    pins += [("s0", "bottom", -0.90, "input"), ("s1", "bottom", 0.0, "input"),
             ("s2", "bottom", 0.90, "input"), ("x", "left", 0.0, "input")]
    out["DEMUX"] = _tall("DEMUX", 1.30, 3.89, pins, "1-8", "数据分配器")

    # 四位总线收发器
    pins = [("a%d" % i, "left", 0.75 - 0.50 * i, "bidirectional") for i in range(4)]
    pins += [("b%d" % i, "right", 0.75 - 0.50 * i, "bidirectional") for i in range(4)]
    pins += [("dir", "bottom", -0.40, "input"), ("oe", "bottom", 0.40, "input")]
    out["BUS_XCVR"] = _tall("BUS_XCVR", 0.72, 2.30, pins, "XCVR", "四位总线收发器")

    # 四位并行寄存器/移位寄存器（单独 4 个输出）
    pins = [("din", "left", 0.45, "input"), ("clk", "left", 0.0, "input"),
            ("clr", "left", -0.45, "input"), ("q0", "right", 0.55, "output"),
            ("q1", "right", 0.18, "output"), ("q2", "right", -0.18, "output"),
            ("q3", "right", -0.55, "output")]
    out["SHIFT_REG"] = _tall("SHIFT_REG", 0.72, 2.10, pins, "SRG4", "四位移位寄存器")

    # 四位加法器：左 8 输入（A3..A0 / B3..B0），右 4 和，底部进位
    pins = [("a%d" % i, "left", 0.88 - 0.20 * i, "input") for i in range(4)]
    pins += [("b%d" % i, "left", -0.08 - 0.20 * i, "input") for i in range(4)]
    pins += [("cin", "bottom", -0.70, "input"), ("cout", "bottom", 0.70, "output")]
    pins += [("s%d" % i, "right", 0.60 - 0.40 * i, "output") for i in range(4)]
    out["ADD4"] = _tall("ADD4", 1.25, 2.40, pins, "ADD4", "四位加法器")

    # 2-4 译码器 / 4-2 编码器
    pins = [("a0", "left", 0.35, "input"), ("a1", "left", 0.0, "input"),
            ("a2", "left", -0.35, "input")]
    pins += [("y%d" % i, "right", 0.55 - 0.3667 * i, "output") for i in range(4)]
    out["DEC"] = _tall("DEC", 0.65, 2.70, pins, "DEC", "二线四线译码器")

    pins = [("i%d" % i, "left", 0.70 - 0.4667 * i, "input") for i in range(4)]
    pins += [("y%d" % i, "right", 0.50 - 0.50 * i, "output") for i in range(2)]
    out["ENC"] = _tall("ENC", 0.65, 1.45, pins, "ENC", "四线二线编码器")

    # 半加器 / 全加器
    out["HA"] = _tall("HA", 0.65, 0.95,
                       [("a", "left", 0.55, "input"), ("b", "left", 0.0, "input"),
                        ("s", "right", 0.45, "output"), ("cout", "right", -0.45, "output")],
                       "HA", "半加器")
    out["FA"] = _tall("FA", 0.70, 1.15,
                       [("a", "left", 0.60, "input"), ("b", "left", 0.15, "input"),
                        ("cin", "left", -0.60, "input"),
                        ("s", "right", 0.35, "output"), ("cout", "right", -0.50, "output")],
                       "FA", "全加器")

    # D 锁存器：D/EN 在左，Q/QN 在右，去掉旧符号底部挤在一起的 EN/Q
    out["DLatch"] = _tall("DLatch", 0.62, 1.05,
                           [("d", "left", 0.45, "input"), ("en", "left", -0.30, "input"),
                            ("q", "right", 0.40, "output"), ("qn", "right", -0.40, "output")],
                           "DL", "D 锁存器")

    # 串入并出移位寄存器（2 位）
    out["SRG"] = _tall("SRG", 0.65, 1.25,
                        [("ser", "left", 0.60, "input"), ("clk", "left", 0.0, "input"),
                         ("clr", "left", -0.60, "input"),
                         ("qa", "right", 0.35, "output"), ("qb", "right", -0.35, "output")],
                        "SRG", "移位寄存器")
    return out


def build_analog_block_overrides():
    """易与标签打架的模拟/射频功能块重绘（这些类在旧 225 语料中未使用）。"""
    out = {}
    out["MULT"] = _box_symbol("MULT", "amplifier", 0.62, 1.05,
                               [("in1", "left", 0.55, "input"), ("in2", "left", -0.55, "input"),
                                ("out", "right", 0.0, "output")],
                               "MULT", "模拟乘法器", label_size=0.55)
    out["FILTER"] = _box_symbol("FILTER", "amplifier", 0.72, 0.62,
                                 [("1", "left", 0.0, "passive"), ("2", "right", 0.0, "passive")],
                                 "FLT", "滤波器", label_size=0.55)
    out["VCO"] = _box_symbol("VCO", "block", 0.78, 1.25,
                              [("vin", "left", 0.10, "input"), ("out", "right", 0.10, "output"),
                               ("vcc", "top", 0.0, "power_in"), ("gnd", "bottom", 0.45, "power_in")],
                              "VCO", "压控振荡器", label_size=0.55)
    out["OSCILLATOR"] = _box_symbol("OSCILLATOR", "block", 0.78, 1.20,
                                     [("en", "left", 0.15, "input"), ("out", "right", 0.15, "output"),
                                      ("vcc", "top", 0.0, "power_in"), ("gnd", "bottom", 0.45, "power_in")],
                                     "OSC", "振荡器模块", label_size=0.55)
    out["OTA"] = _box_symbol("OTA", "amplifier", 0.74, 1.00,
                              [("inp", "left", 0.50, "input"), ("inn", "left", -0.50, "input"),
                               ("out", "right", 0.0, "output"), ("iabc", "bottom", 0.35, "passive")],
                              "OTA", "跨导运算放大器", label_size=0.55)
    out["SAMPLE_HOLD"] = _box_symbol("SAMPLE_HOLD", "block", 0.74, 1.00,
                                      [("in", "left", 0.40, "input"), ("clk", "left", -0.50, "input"),
                                       ("out", "right", 0.30, "output"), ("gnd", "bottom", 0.35, "power_in")],
                                      "S/H", "采样保持器", label_size=0.55)
    return out


def build_rf_block_overrides():
    """VGA / AGC 等旧三角符号容易与内部 GND、引脚名重叠，统一改为高体框。"""
    out = {}
    out["VGA"] = _box_symbol("VGA", "amplifier", 0.74, 1.10,
                              [("inp", "left", 0.42, "input"), ("inn", "left", -0.42, "input"),
                               ("out", "right", 0.0, "output")],
                              "VGA", "可变增益放大器", label_size=0.55)
    out["AGC"] = _box_symbol("AGC", "block", 0.82, 1.25,
                              [("in", "left", 0.38, "input"), ("ctrl", "left", -0.45, "input"),
                               ("out", "right", 0.30, "output"), ("gnd", "bottom", 0.42, "power_in")],
                              "AGC", "自动增益控制", label_size=0.55)
    return out
