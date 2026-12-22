#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3 新增符号类（104 → 200）。

全部是**常见器件**，按类分十组；几何用 canonical.py 的图元助手拼装，
每条引线都落在引脚/本体上，bbox 由 `_tight_bbox` 收紧——不写死块框。

分组（新增 96 类）：
  passive 22 · source 3 · diode 10 · transistor 8 · amplifier 10
  logic 20 · block 4 · connector 8 · power 7 · transducer 4
"""
from __future__ import annotations

from typing import Any, Iterable

from .canonical import (_arrow_head, _circle, _pin, _poly, _polygon, _text,
                       _tight_bbox)
from .spec import SymbolSpec


# ---------------------------------------------------------------------------
# 通用骨架
# ---------------------------------------------------------------------------
def _finish(kind: str, klass: str, body: list[dict[str, Any]],
            pins: list[dict[str, Any]], desc: str) -> SymbolSpec:
    return SymbolSpec(kind=kind, klass=klass, pins=pins, body=body,
                      native={"anchor": "center"}, bbox=_tight_bbox(pins, body),
                      texts=[], variants={}, capability="both",
                      description=desc, anchor_frame="block")


def _two(kind: str, klass: str, body_mid: Iterable[dict[str, Any]], desc: str,
         *, left_end: float = -0.18, right_end: float = 0.18,
         y: float = 0.0, extra_pins: list[dict[str, Any]] | None = None,
         pin_names: tuple[str, str] = ("1", "2")) -> SymbolSpec:
    body = [_poly([(-0.5, y), (left_end, y)])]
    body.extend(body_mid)
    body.append(_poly([(right_end, y), (0.5, y)]))
    pins = [_pin(pin_names[0], -0.5, y, "left", 1),
            _pin(pin_names[1], 0.5, y, "right", 2)]
    if extra_pins:
        pins.extend(extra_pins)
    return _finish(kind, klass, body, pins, desc)


def _rect_mid(hw: float = 0.18, hh: float = 0.12) -> list[dict[str, Any]]:
    return [{"op": "polygon", "pts": [[-hw, -hh], [hw, -hh], [hw, hh],
                                       [-hw, hh], [-hw, -hh]], "width": 1.4}]


def _box_symbol(kind: str, klass: str, w: float, h: float,
                pins_spec: Iterable[tuple[str, str, float, str]],
                label: str | None, desc: str, *,
                right_shift: float = 0.0,
                extra_body: Iterable[dict[str, Any]] | None = None,
                label_size: float = 0.62) -> SymbolSpec:
    body: list[dict[str, Any]] = [
        {"op": "polygon", "pts": [[-w, -h], [w, -h], [w, h], [-w, h],
                                   [-w, -h]], "width": 1.4}]
    pins: list[dict[str, Any]] = []
    number = 1
    for name, side, offset, etype in pins_spec:
        if side == "left":
            x, y, direction = -w, offset * h, "left"
        elif side == "right":
            x, y, direction = w + right_shift, offset * h, "right"
        elif side == "top":
            x, y, direction = offset * w, h, "up"
        elif side == "bottom":
            x, y, direction = offset * w, -h, "down"
        else:
            raise ValueError("bad side %r" % side)
        pins.append(_pin(name, x, y, direction, number, etype))
        number += 1
    if label:
        body.append(_text(0.0, 0.0, label, label_size))
    if extra_body:
        body.extend(extra_body)
    if right_shift:
        body.append(_poly([(w, 0.0), (w + right_shift, 0.0)]))
    return _finish(kind, klass, body, pins, desc)


def _stack(names: Iterable[str], side: str, span: float = 0.8,
           etype: str = "input") -> list[tuple[str, str, float, str]]:
    names = list(names)
    if len(names) == 1:
        offs = [0.0]
    else:
        offs = [-span + 2.0 * span * idx / (len(names) - 1)
                for idx in range(len(names))]
    return [(name, side, off, etype) for name, off in zip(names, offs)]


def _circle_source(kind: str, inner: Iterable[dict[str, Any]], desc: str,
                   klass: str = "source") -> SymbolSpec:
    body = [_circle(0.0, 0.0, 0.5, 1.4)]
    body.extend(inner)
    pins = [_pin("1", -0.5, 0.0, "left", 1), _pin("2", 0.5, 0.0, "right", 2)]
    return _finish(kind, klass, body, pins, desc)


def _coax(kind: str, desc: str) -> SymbolSpec:
    body = [_circle(0.0, 0.0, 0.32, 1.4), _circle(0.0, 0.0, 0.04, 1.0, True),
            _poly([(-0.5, 0.0), (-0.32, 0.0)]),
            _poly([(0.0, -0.5), (0.0, -0.32)])]
    pins = [_pin("1", -0.5, 0.0, "left", 1),
            _pin("2", 0.0, -0.5, "down", 2)]
    return _finish(kind, "connector", body, pins, desc)


def _power(kind: str, label: str, desc: str, *, ground: bool = False) -> SymbolSpec:
    # 标签避开竖引线/接地横线；VCC 类横杠在上、文字在下，地符号文字下沉。
    body = [_poly([(0.0, 0.5), (0.0, 0.16 if ground else 0.20)])]
    if ground:
        body.extend([_poly([(-0.30, 0.16), (0.30, 0.16)]),
                     _poly([(-0.20, 0.03), (0.20, 0.03)]),
                     _poly([(-0.10, -0.10), (0.10, -0.10)])])
        body.append(_text(0.0, -0.34, label, 0.44))
    else:
        body.extend([_poly([(-0.18, 0.20), (0.18, 0.20)]),
                     _text(0.0, 0.0, label, 0.46)])
    pins = [_pin("1", 0.0, 0.5, "up", 1, "power_in")]
    return _finish(kind, "power", body, pins, desc)


# ---------------------------------------------------------------------------
# passive（22）
# ---------------------------------------------------------------------------
def _passive() -> dict[str, SymbolSpec]:
    out: dict[str, SymbolSpec] = {}
    out["R_shunt"] = _two("R_shunt", "passive", _rect_mid() + [_text(0, 0, "S", 0.45)],
                          "分流电阻")
    arrow = [_poly([(-0.30, -0.30), (0.30, 0.30)]),
             _arrow_head((-0.30, -0.30), (0.30, 0.30), at=0.9, size=0.09)]
    out["R_var"] = _two("R_var", "passive", _rect_mid() + arrow, "可变电阻")
    plate = [_poly([(-0.05, -0.18), (-0.05, 0.18)]),
             _poly([(0.05, -0.18), (0.05, 0.18)])]
    out["C_var"] = _two("C_var", "passive", plate + arrow, "可变电容",
                        left_end=-0.05, right_end=0.05)
    out["C_trim"] = _two("C_trim", "passive",
                         plate + arrow + [_text(0.27, -0.28, "T", 0.45)],
                         "微调电容", left_end=-0.05, right_end=0.05)
    super_plate = [_poly([(-0.12, -0.18), (-0.12, 0.18)]),
                   _poly([(-0.04, -0.18), (-0.04, 0.18)]),
                   _poly([(0.04, -0.18), (0.04, 0.18)]),
                   _poly([(0.12, -0.18), (0.12, 0.18)])]
    out["C_super"] = _two("C_super", "passive", super_plate, "超级电容",
                          left_end=-0.12, right_end=0.12)
    coil = []
    for offset in (-0.30, -0.10, 0.10, 0.30):
        coil.append({"op": "arc", "c": [offset, 0.15], "r": 0.10, "ry": 0.10,
                     "start": 0.0, "end": 180.0, "width": 1.4})
        coil.append({"op": "arc", "c": [offset, -0.15], "r": 0.10, "ry": 0.10,
                     "start": 0.0, "end": 180.0, "width": 1.4})
    coil += [_poly([(-0.42, 0.05), (0.42, 0.05)], 0.8),
             _poly([(-0.42, -0.05), (0.42, -0.05)], 0.8),
             _poly([(-0.6, 0.15), (-0.4, 0.15)]),
             _poly([(-0.6, -0.15), (-0.4, -0.15)]),
             _poly([(0.4, 0.15), (0.6, 0.15)]),
             _poly([(0.4, -0.15), (0.6, -0.15)])]
    out["L_coupled"] = _finish(
        "L_coupled", "passive", coil,
        [_pin("p1", -0.6, 0.15, "left", 1), _pin("p2", -0.6, -0.15, "left", 2),
         _pin("s1", 0.6, 0.15, "right", 3), _pin("s2", 0.6, -0.15, "right", 4)],
        "耦合电感")
    out["FERRITE_BEAD"] = _two(
        "FERRITE_BEAD", "passive",
        _rect_mid(0.20, 0.12) + [_poly([(-0.28, -0.20), (0.28, 0.20)], 0.9)],
        "磁珠")
    out["FUSE_PTC"] = _two("FUSE_PTC", "passive",
                           _rect_mid() + [_text(0, 0, "PTC", 0.42)], "自恢复保险丝")
    out["VARISTOR"] = _two("VARISTOR", "passive",
                           _rect_mid() + arrow, "压敏电阻")

    # SPDT
    body = [_poly([(-0.5, 0.0), (-0.18, 0.0)]),
            _circle(-0.18, 0.0, 0.025, 1.0, True),
            _poly([(-0.18, 0.0), (0.35, 0.28)]),
            _circle(0.38, 0.30, 0.025, 1.0, True),
            _circle(0.38, -0.30, 0.025, 1.0, True),
            _poly([(0.5, 0.30), (0.38, 0.30)]),
            _poly([(0.5, -0.30), (0.38, -0.30)])]
    out["SW_SPDT"] = _finish("SW_SPDT", "passive", body,
                             [_pin("1", -0.5, 0.0, "left", 1),
                              _pin("2", 0.5, 0.30, "right", 2),
                              _pin("3", 0.5, -0.30, "right", 3)], "单刀双掷开关")

    dpst = []
    for y in (0.25, -0.25):
        dpst += [_poly([(-0.5, y), (-0.18, y)]),
                 _circle(-0.18, y, 0.025, 1.0, True),
                 _poly([(-0.18, y), (0.30, y + 0.18)]),
                 _circle(0.34, y + 0.06, 0.025, 1.0, True),
                 _poly([(0.5, y), (0.34, y + 0.06)])]
    out["SW_DPST"] = _finish("SW_DPST", "passive", dpst,
                             [_pin("1", -0.5, 0.25, "left", 1),
                              _pin("2", 0.5, 0.25, "right", 2),
                              _pin("3", -0.5, -0.25, "left", 3),
                              _pin("4", 0.5, -0.25, "right", 4)], "双刀单掷开关")

    dpdt = []
    for y in (0.30, -0.15):
        dpdt += [_poly([(-0.5, y), (-0.18, y)]),
                 _circle(-0.18, y, 0.025, 1.0, True),
                 _poly([(-0.18, y), (0.35, y + 0.25)]),
                 _circle(0.38, y + 0.27, 0.025, 1.0, True),
                 _circle(0.38, y - 0.27, 0.025, 1.0, True),
                 _poly([(0.5, y + 0.27), (0.38, y + 0.27)]),
                 _poly([(0.5, y - 0.27), (0.38, y - 0.27)])]
    out["SW_DPDT"] = _finish("SW_DPDT", "passive", dpdt,
                             [_pin("1", -0.5, 0.30, "left", 1),
                              _pin("2", 0.5, 0.57, "right", 2),
                              _pin("3", 0.5, 0.03, "right", 3),
                              _pin("4", -0.5, -0.15, "left", 4),
                              _pin("5", 0.5, 0.12, "right", 5),
                              _pin("6", 0.5, -0.42, "right", 6)], "双刀双掷开关")

    reed = [_poly([(-0.5, 0.0), (-0.35, 0.0)]),
            _poly([(-0.35, -0.12), (0.35, -0.12)]),
            _poly([(-0.35, 0.12), (0.35, 0.12)]),
            _poly([(-0.35, 0.0), (-0.05, 0.06)]),
            _poly([(0.35, 0.0), (0.05, -0.06)]),
            _poly([(0.35, 0.0), (0.5, 0.0)])]
    out["SW_REED"] = _finish("SW_REED", "passive", reed,
                             [_pin("1", -0.5, 0.0, "left", 1),
                              _pin("2", 0.5, 0.0, "right", 2)], "干簧管")

    xtal = [
        {"op": "polygon", "pts": [[-0.22, -0.18], [0.22, -0.18],
                                   [0.22, 0.18], [-0.22, 0.18],
                                   [-0.22, -0.18]], "width": 1.4},
        _poly([(-0.5, -0.10), (-0.22, -0.10)]),
        _poly([(-0.5, 0.10), (-0.22, 0.10)]),
        _poly([(0.22, 0.10), (0.5, 0.10)]),
        _poly([(0.22, -0.10), (0.5, -0.10)]),
    ]
    out["XTAL_4P"] = _finish("XTAL_4P", "passive", xtal,
                             [_pin("1", -0.5, -0.10, "left", 1),
                              _pin("2", -0.5, 0.10, "left", 2),
                              _pin("3", 0.5, 0.10, "right", 3),
                              _pin("4", 0.5, -0.10, "right", 4)], "四脚晶振")
    out["OSCILLATOR"] = _box_symbol(
        "OSCILLATOR", "passive", 0.55, 0.40,
        [("en", "left", 0.4, "input"), ("vcc", "top", 0.0, "power_in"),
         ("gnd", "bottom", 0.0, "power_in"), ("out", "right", 0.0, "output")],
        "OSC", "振荡器")
    out["TERMINAL"] = _finish(
        "TERMINAL", "passive",
        [{"op": "polygon", "pts": [[-0.40, -0.20], [0.40, -0.20],
                                    [0.40, 0.20], [-0.40, 0.20],
                                    [-0.40, -0.20]], "width": 1.4},
         _circle(-0.20, 0.0, 0.11, 1.2), _circle(0.20, 0.0, 0.11, 1.2),
         _poly([(-0.5, 0.0), (-0.40, 0.0)]), _poly([(0.40, 0.0), (0.5, 0.0)])],
        [_pin("1", -0.5, 0.0, "left", 1), _pin("2", 0.5, 0.0, "right", 2)],
        "接线端子")
    out["JACK"] = _box_symbol("JACK", "passive", 0.40, 0.30,
                              [("1", "left", 0.0, "passive"),
                               ("2", "right", 0.0, "passive")],
                              "JACK", "耳机插座", label_size=0.45)
    out["PLUG"] = _box_symbol("PLUG", "passive", 0.40, 0.30,
                              [("1", "left", 0.0, "passive"),
                               ("2", "right", 0.0, "passive")],
                              "PLUG", "插头", label_size=0.45)
    out["BNC"] = _coax("BNC", "BNC 同轴连接器")
    out["SMA"] = _coax("SMA", "SMA 同轴连接器")
    out["USB_CONN"] = _box_symbol(
        "USB_CONN", "passive", 0.60, 0.30,
        [("vbus", "left", 0.5, "power_in"), ("dm", "left", -0.5, "bidirectional"),
         ("dp", "right", 0.5, "bidirectional"), ("gnd", "right", -0.5, "power_in")],
        "USB", "USB 连接器")
    rj45_pins = [("p%d" % (i + 1), "bottom", -0.75 + 1.5 * i / 7.0, "passive")
                 for i in range(8)]
    out["RJ45"] = _box_symbol("RJ45", "passive", 0.55, 0.30, rj45_pins,
                              "RJ45", "网口", label_size=0.45)
    # RJ45 的 8 个引脚在框外 → 需要引线
    spec = out["RJ45"]
    body = list(spec.body)
    for pin in spec.pins:
        if pin["dir"] == "down":
            body.append(_poly([(pin["at"][0], -0.30), (pin["at"][0], pin["at"][1])]))
    out["RJ45"] = _finish("RJ45", "passive", body, spec.pins, spec.description)
    return out


# ---------------------------------------------------------------------------
# source（3）
# ---------------------------------------------------------------------------
def _source() -> dict[str, SymbolSpec]:
    out = {}
    sine = [_poly([(-0.34, 0.0), (-0.26, 0.10), (-0.18, 0.14), (-0.10, 0.10),
                   (-0.02, 0.0), (0.06, -0.10), (0.14, -0.14), (0.22, -0.10),
                   (0.30, 0.0)])]
    out["IAC"] = _circle_source("IAC", sine, "交流电流源")
    pulse = [_poly([(-0.32, -0.12), (-0.14, -0.12), (-0.14, 0.12),
                    (0.06, 0.12), (0.06, -0.12), (0.26, -0.12), (0.32, -0.12)])]
    out["V_PULSE"] = _circle_source("V_PULSE", pulse, "脉冲电压源")
    noise = [_poly([(-0.32, 0.0), (-0.24, 0.10), (-0.16, -0.08), (-0.08, 0.12),
                    (0.0, -0.10), (0.08, 0.06), (0.16, -0.12), (0.24, 0.08),
                    (0.32, 0.0)])]
    out["V_NOISE"] = _circle_source("V_NOISE", noise, "噪声电压源")
    return out


# ---------------------------------------------------------------------------
# diode（10）
# ---------------------------------------------------------------------------
def _diode_body(extra: Iterable[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    body = [
        _poly([(-0.5, 0.0), (-0.18, 0.0)]),
        _polygon([(-0.18, 0.17), (-0.18, -0.17), (0.15, 0.0), (-0.18, 0.17)]),
        _poly([(0.15, -0.17), (0.15, 0.17)]),
        _poly([(0.15, 0.0), (0.5, 0.0)]),
    ]
    if extra:
        body.extend(extra)
    return body


def _diode_symbol(kind: str, desc: str, extra: Iterable[dict[str, Any]] | None = None,
           klass: str = "diode") -> SymbolSpec:
    return _finish(kind, klass, _diode_body(extra),
                   [_pin("1", -0.5, 0.0, "left", 1),
                    _pin("2", 0.5, 0.0, "right", 2)], desc)


def _diodes() -> dict[str, SymbolSpec]:
    out = {}
    led_arrows = [_poly([(0.02, 0.18), (0.20, 0.38)]),
                  _arrow_head((0.02, 0.18), (0.20, 0.38), at=0.95, size=0.08),
                  _poly([(0.14, 0.14), (0.32, 0.34)]),
                  _arrow_head((0.14, 0.14), (0.32, 0.34), at=0.95, size=0.08)]
    out["D_led_bi"] = _diode_symbol("D_led_bi", "双色发光二极管",
                             led_arrows + [
                                 _polygon([(0.15, 0.17), (0.15, -0.17),
                                           (-0.18, 0.0), (0.15, 0.17)], 1.2)])
    out["D_laser"] = _diode_symbol("D_laser", "激光二极管",
                            [_poly([(0.02, 0.18), (0.26, 0.18)]),
                             _arrow_head((0.02, 0.18), (0.26, 0.18), at=1.0, size=0.08),
                             _poly([(0.02, 0.28), (0.26, 0.28)]),
                             _arrow_head((0.02, 0.28), (0.26, 0.28), at=1.0, size=0.08)])
    out["D_pin"] = _diode_symbol("D_pin", "PIN 二极管", [_text(0.0, 0.26, "PIN", 0.42)])
    out["D_tunnel"] = _diode_symbol("D_tunnel", "隧道二极管", [
        _poly([(0.15, 0.17), (0.15, -0.17)]),
        _poly([(0.08, 0.17), (0.22, 0.17)]),
        _poly([(0.08, -0.17), (0.22, -0.17)])])
    out["D_avalanche"] = _diode_symbol("D_avalanche", "雪崩二极管", [
        _poly([(0.21, 0.17), (0.21, -0.17)]),
        _poly([(0.27, 0.10), (0.27, -0.10)])])
    out["D_fast"] = _diode_symbol("D_fast", "快恢复二极管", [_text(0.0, 0.26, "F", 0.5)])
    out["D_current_reg"] = _diode_symbol("D_current_reg", "恒流二极管",
                                  [_text(0.0, 0.26, "CR", 0.42)])
    out["D_photovoltaic"] = _diode_symbol("D_photovoltaic", "光伏电池", [
        _poly([(0.36, 0.38), (0.14, 0.20)]),
        _arrow_head((0.36, 0.38), (0.14, 0.20), at=0.95, size=0.08),
        _poly([(0.44, 0.28), (0.22, 0.10)]),
        _arrow_head((0.44, 0.28), (0.22, 0.10), at=0.95, size=0.08)])
    out["D_bridge"] = _box_symbol(
        "D_bridge", "diode", 0.50, 0.40,
        [("ac1", "left", 0.55, "passive"), ("ac2", "left", -0.55, "passive"),
         ("vp", "right", 0.55, "passive"), ("vm", "right", -0.55, "passive")],
        "BR", "桥式整流器")
    out["D_array"] = _box_symbol(
        "D_array", "diode", 0.60, 0.50,
        [("a1", "left", 0.6, "passive"), ("a2", "left", 0.2, "passive"),
         ("a3", "left", -0.2, "passive"), ("a4", "left", -0.6, "passive"),
         ("k1", "right", 0.6, "passive"), ("k2", "right", 0.2, "passive"),
         ("k3", "right", -0.2, "passive"), ("k4", "right", -0.6, "passive")],
        "DA", "二极管阵列")
    return out


# ---------------------------------------------------------------------------
# transistor（8）
# ---------------------------------------------------------------------------
def _transistor() -> dict[str, SymbolSpec]:
    out = {}
    # 达林顿 NPN 对：两只晶体管复合，B 为第一只基极，C 共集，E 为第二只发射极
    dar = [
        # 一个管壳内画两级 NPN：T1 基极=B，T1/T2 集电极共接 C，
        # T1 发射极直接驱动 T2 基极，T2 发射极=E。
        _circle(0.04, -0.06, 0.52, 1.4),
        _poly([(-0.70, 0.0), (-0.40, 0.0)]),
        _poly([(-0.40, -0.20), (-0.40, 0.20)], 1.8),
        _poly([(-0.40, 0.12), (-0.22, 0.32), (0.16, 0.32)]),
        _poly([(0.16, 0.32), (0.16, 0.55)]),
        _poly([(-0.40, -0.12), (-0.06, -0.26)]),
        _arrow_head((-0.40, -0.12), (-0.06, -0.26), at=0.78, size=0.10),
        _poly([(-0.06, -0.42), (-0.06, -0.10)], 1.8),
        _poly([(-0.06, -0.14), (0.14, 0.06), (0.16, 0.32)]),
        _poly([(-0.06, -0.38), (0.36, -0.46)]),
        _arrow_head((-0.06, -0.38), (0.36, -0.46), at=0.72, size=0.10),
        _poly([(0.36, -0.46), (0.56, -0.55)]),
    ]
    out["Q_darlington"] = _finish(
        "Q_darlington", "transistor", dar,
        [_pin("B", -0.70, 0.0, "left", 1, "input"),
         _pin("C", 0.16, 0.55, "up", 2, "passive"),
         _pin("E", 0.56, -0.55, "down", 3, "passive")], "达林顿晶体管（NPN 复合）")
    out["Q_npn_array"] = _box_symbol(
        "Q_npn_array", "transistor", 0.60, 0.50,
        [("b1", "left", 0.6, "input"), ("b2", "left", -0.6, "input"),
         ("c1", "right", 0.6, "passive"), ("c2", "right", -0.6, "passive"),
         ("e1", "bottom", -0.5, "passive"), ("e2", "bottom", 0.5, "passive")],
        "NPNx2", "双 NPN 晶体管")
    out["Q_pnp_array"] = _box_symbol(
        "Q_pnp_array", "transistor", 0.60, 0.50,
        [("b1", "left", 0.6, "input"), ("b2", "left", -0.6, "input"),
         ("c1", "right", 0.6, "passive"), ("c2", "right", -0.6, "passive"),
         ("e1", "bottom", -0.5, "passive"), ("e2", "bottom", 0.5, "passive")],
        "PNPx2", "双 PNP 晶体管")
    out["M_dual_n"] = _box_symbol(
        "M_dual_n", "transistor", 0.60, 0.50,
        [("g1", "left", 0.6, "input"), ("g2", "left", -0.6, "input"),
         ("d1", "right", 0.6, "passive"), ("d2", "right", -0.6, "passive"),
         ("s1", "bottom", -0.5, "passive"), ("s2", "bottom", 0.5, "passive")],
        "NMOSx2", "双 N 沟道 MOSFET")
    out["M_dual_p"] = _box_symbol(
        "M_dual_p", "transistor", 0.60, 0.50,
        [("g1", "left", 0.6, "input"), ("g2", "left", -0.6, "input"),
         ("d1", "right", 0.6, "passive"), ("d2", "right", -0.6, "passive"),
         ("s1", "bottom", -0.5, "passive"), ("s2", "bottom", 0.5, "passive")],
        "PMOSx2", "双 P 沟道 MOSFET")

    def _ujt(kind: str, desc: str, *, put: bool = False) -> SymbolSpec:
        # 国标单结晶体管：基极条 + 斜向发射极箭头指向基极条；PUT 增加门极引线
        body = [_poly([(0.08, -0.35), (0.08, 0.35)], 1.9),
                _poly([(0.08, 0.35), (0.08, 0.55)]),
                _poly([(0.08, -0.35), (0.08, -0.55)]),
                _poly([(-0.55, 0.10), (-0.16, 0.10)]),
                _poly([(-0.16, 0.10), (0.06, 0.0)]),
                _arrow_head((-0.16, 0.10), (0.06, 0.0), at=0.94, size=0.11)]
        pins = [_pin("A", -0.55, 0.10, "left", 1),
                _pin("B2", 0.08, 0.55, "up", 2),
                _pin("B1", 0.08, -0.55, "down", 3)]
        if put:
            body.append(_poly([(0.08, -0.22), (0.55, -0.22)]))
            pins.append(_pin("G", 0.55, -0.22, "right", 4))
        return _finish(kind, "transistor", body, pins, desc)

    out["UJT"] = _ujt("UJT", "单结晶体管")
    out["PUT"] = _ujt("PUT", "可编程单结晶体管", put=True)
    # GaN HEMT 按 N 沟道耗尽型 MOSFET 画法（栅极绝缘、连续沟道、源/漏对称）
    gan = [
        _poly([(-0.55, 0.0), (-0.24, 0.0)]),
        _poly([(-0.24, -0.24), (-0.24, 0.24)], 1.8),
        _poly([(-0.10, -0.27), (-0.10, 0.27)], 1.8),
        _poly([(0.16, 0.45), (0.16, 0.22), (-0.10, 0.22)]),
        _poly([(0.16, -0.45), (0.16, -0.22), (-0.10, -0.22)]),
        _poly([(-0.10, 0.0), (0.10, 0.0)]),
        _arrow_head((-0.10, 0.0), (0.10, 0.0), at=0.95, size=0.09),
    ]
    out["M_gan"] = _finish(
        "M_gan", "transistor", gan,
        [_pin("G", -0.55, 0.0, "left", 1, "input"),
         _pin("D", 0.16, 0.45, "up", 2, "passive"),
         _pin("S", 0.16, -0.45, "down", 3, "passive")], "GaN HEMT")
    return out


# ---------------------------------------------------------------------------
# amplifier（10）
# ---------------------------------------------------------------------------
def _amp_triangle(kind: str, desc: str, pins_spec: list[tuple[str, float, float, str]],
                  inner: Iterable[dict[str, Any]] | None = None,
                  klass: str = "amplifier") -> SymbolSpec:
    body = [_polygon([(-0.55, 0.55), (-0.55, -0.55), (0.55, 0.0),
                      (-0.55, 0.55)])]
    pins = []
    for idx, (name, x, y, direction) in enumerate(pins_spec):
        etype = "output" if direction == "right" else (
            "input" if direction == "left" else "passive")
        pins.append(_pin(name, x, y, direction, idx + 1, etype))
        if direction == "left":
            body.append(_poly([(x, y), (-0.55, y)]))
        elif direction == "right":
            body.append(_poly([(0.55, 0.0), (x, y)]))
        elif direction == "down":
            # 三角形底边在 x 处的 y：(-0.55,-0.55) → (0.55,0)
            edge_y = -0.55 + 0.5 * (float(x) + 0.55)
            body.append(_poly([(x, y), (x, edge_y)]))
    if inner:
        body.extend(inner)
    return _finish(kind, klass, body, pins, desc)


def _amplifier() -> dict[str, SymbolSpec]:
    out = {}
    out["INA"] = _amp_triangle(
        "INA", "仪表放大器",
        [("inp", -0.80, 0.35, "left"), ("inn", -0.80, -0.35, "left"),
         ("out", 0.80, 0.0, "right"), ("ref", 0.0, -0.55, "down")],
        [_text(-0.42, 0.28, "+", 0.7), _text(-0.42, -0.28, "-", 0.7),
         _text(0.12, 0.0, "INA", 0.45)])
    out["VGA"] = _amp_triangle(
        "VGA", "可变增益放大器",
        [("inp", -0.80, 0.35, "left"), ("inn", -0.80, -0.35, "left"),
         ("out", 0.80, 0.0, "right")],
        [_poly([(-0.35, -0.45), (0.35, 0.45)]),
         _arrow_head((-0.35, -0.45), (0.35, 0.45), at=1.0, size=0.10),
         _text(-0.42, 0.31, "VGA", 0.28)])
    out["LOGAMP"] = _amp_triangle(
        "LOGAMP", "对数放大器",
        [("in", -0.80, 0.0, "left"), ("out", 0.80, 0.0, "right")],
        [_poly([(-0.30, -0.30), (-0.15, -0.10), (0.0, 0.0), (0.15, 0.06),
                (0.30, 0.08)], 1.2), _text(0.05, 0.28, "LOG", 0.40)])
    out["SAMPLE_HOLD"] = _box_symbol(
        "SAMPLE_HOLD", "amplifier", 0.55, 0.40,
        [("in", "left", 0.4, "input"), ("clk", "left", -0.4, "input"),
         ("out", "right", 0.4, "output"), ("gnd", "bottom", 0.0, "power_in")],
        "S/H", "采样保持器")
    timer_pins = [("trig", "left", 0.75, "input"), ("thr", "left", 0.25, "input"),
                  ("reset", "left", -0.25, "input"), ("ctrl", "left", -0.75, "input"),
                  ("out", "right", 0.75, "output"), ("disch", "right", 0.25, "output"),
                  ("vcc", "right", -0.25, "power_in"), ("gnd", "right", -0.75, "power_in")]
    out["TIMER555"] = _box_symbol("TIMER555", "amplifier", 0.70, 0.60, timer_pins,
                                  "555", "555 定时器")
    out["VCO"] = _box_symbol(
        "VCO", "amplifier", 0.55, 0.40,
        [("vin", "left", 0.0, "input"), ("out", "right", 0.0, "output"),
         ("vcc", "top", 0.0, "power_in"), ("gnd", "bottom", 0.0, "power_in")],
        "VCO", "压控振荡器")
    out["PLL"] = _box_symbol(
        "PLL", "amplifier", 0.55, 0.40,
        [("ref", "left", 0.4, "input"), ("fb", "left", -0.4, "input"),
         ("out", "right", 0.0, "output"), ("vtune", "top", 0.0, "passive")],
        "PLL", "锁相环")
    body = [_circle(0.0, 0.0, 0.40, 1.4),
            _poly([(-0.28, -0.28), (0.28, 0.28)]),
            _poly([(-0.28, 0.28), (0.28, -0.28)]),
            _poly([(-0.55, 0.0), (-0.40, 0.0)]),
            _poly([(0.40, 0.0), (0.55, 0.0)]),
            _poly([(0.0, 0.40), (0.0, 0.55)])]
    out["MIXER"] = _finish("MIXER", "amplifier", body,
                           [_pin("rf", -0.55, 0.0, "left", 1),
                            _pin("lo", 0.0, 0.55, "up", 2),
                            _pin("if", 0.55, 0.0, "right", 3)], "混频器")
    out["PEAK_DET"] = _box_symbol(
        "PEAK_DET", "amplifier", 0.50, 0.35,
        [("in", "left", 0.0, "input"), ("out", "right", 0.0, "output"),
         ("gnd", "bottom", 0.0, "power_in")], "PKD", "峰值检波器")
    out["AGC"] = _box_symbol(
        "AGC", "amplifier", 0.55, 0.40,
        [("in", "left", 0.4, "input"), ("ctrl", "left", -0.4, "input"),
         ("out", "right", 0.4, "output"), ("gnd", "bottom", 0.0, "power_in")],
        "AGC", "自动增益控制")
    return out


# ---------------------------------------------------------------------------
# logic（20）
# ---------------------------------------------------------------------------
def _gate_box(kind: str, label: str, desc: str, inputs: int, *, bubble: bool = False,
              w: float = 0.65, h: float = 0.50, extra_pins=None) -> SymbolSpec:
    names = ["in%d" % (i + 1) for i in range(inputs)]
    pins_spec = _stack(names, "left", 0.75, "input")
    pins_spec.append(("out", "right", 0.0, "output"))
    if extra_pins:
        pins_spec.extend(extra_pins)
    right_shift = 0.16 if bubble else 0.0
    spec = _box_symbol(kind, "logic", w, h, pins_spec, label, desc,
                       right_shift=right_shift, label_size=0.55)
    if bubble:
        spec.body.insert(1, _circle(w + 0.08, 0.0, 0.08, 1.2))
    return spec


def _gate_ansi3(kind: str, base_kind: str, desc: str) -> SymbolSpec:
    """三输入门沿用与二输入门一致的 ANSI 特征形，避免同图混用矩形 IEC 框。"""
    from .canonical import canonical_gates
    base = canonical_gates()[base_kind]
    body = []
    for prim in base.body:
        if (prim.get("op") == "polyline" and len(prim.get("pts") or []) == 2
                and abs(float(prim["pts"][0][0]) + 0.1) < 1e-6
                and abs(float(prim["pts"][1][0]) + 0.1) < 1e-6):
            continue  # 去掉原二输入引线，按三输入重画
        body.append(prim)
    # 输入引线终点落在门体左缘（AND 为 x=0，OR/XOR 为 x≈0.086）
    x_in = 0.0 if base_kind in ("AND", "NAND") else 0.085729
    for y in (0.24, 0.0, -0.24):
        body.append(_poly([(-0.10, y), (x_in, y)]))
    pins = [_pin("in1", -0.10, 0.24, "left", 1, "input"),
            _pin("in2", -0.10, 0.0, "left", 2, "input"),
            _pin("in3", -0.10, -0.24, "left", 3, "input")]
    out_pin = next(p for p in base.pins if str(p["name"]) == "out")
    pins.append(dict(out_pin, number="4"))
    return SymbolSpec(kind=kind, klass="logic", pins=pins, body=body,
                      native={"anchor": "center"}, bbox=_tight_bbox(pins, body),
                      texts=[], variants={}, capability="both",
                      description=desc, anchor_frame="block")


def _logic() -> dict[str, SymbolSpec]:
    out = {}
    out["AND3"] = _gate_ansi3("AND3", "AND", "三输入与门")
    out["OR3"] = _gate_ansi3("OR3", "OR", "三输入或门")
    out["NAND3"] = _gate_ansi3("NAND3", "NAND", "三输入与非门")
    out["NOR3"] = _gate_ansi3("NOR3", "NOR", "三输入或非门")
    out["XOR3"] = _gate_ansi3("XOR3", "XOR", "三输入异或门")
    out["AOI"] = _gate_box("AOI", "&≥1", "与或非门", 4)
    out["OAI"] = _gate_box("OAI", "≥1&", "或与非门", 4)

    def _ff(kind: str, label: str, desc: str, pins_spec, *, clk_bubble=False):
        spec = _box_symbol(kind, "logic", 0.50, 0.50, pins_spec, label, desc,
                           label_size=0.55)
        if clk_bubble:
            for pin in spec.pins:
                if pin["dir"] != "left":
                    continue
                y = float(pin["at"][1])
                pin["at"] = [-0.75, y]
                if pin["name"] == "clk":
                    spec.body.append(_circle(-0.58, y, 0.08, 1.2))
                    spec.body.append(_poly([(-0.75, y), (-0.66, y)]))
                else:
                    spec.body.append(_poly([(-0.75, y), (-0.50, y)]))
            spec = _finish(kind, "logic", spec.body, spec.pins, desc)
        return spec

    out["DFF_NEG"] = _ff("DFF_NEG", "D", "下降沿 D 触发器",
                         [("d", "left", 0.4, "input"), ("clk", "left", -0.4, "input"),
                          ("q", "right", 0.4, "output"), ("qn", "right", -0.4, "output")],
                         clk_bubble=True)
    out["DFF_EN"] = _ff("DFF_EN", "D", "带使能 D 触发器",
                        [("d", "left", 0.5, "input"), ("en", "left", 0.0, "input"),
                         ("clk", "left", -0.5, "input"), ("q", "right", 0.4, "output"),
                         ("qn", "right", -0.4, "output")])
    out["JKFF_NEG"] = _ff("JKFF_NEG", "JK", "下降沿 JK 触发器",
                          [("j", "left", 0.6, "input"), ("k", "left", 0.2, "input"),
                           ("clk", "left", -0.2, "input"), ("q", "right", 0.4, "output"),
                           ("qn", "right", -0.4, "output")], clk_bubble=True)
    out["TFF_NEG"] = _ff("TFF_NEG", "T", "下降沿 T 触发器",
                         [("t", "left", 0.3, "input"), ("clk", "left", -0.3, "input"),
                          ("q", "right", 0.3, "output"), ("qn", "right", -0.3, "output")],
                         clk_bubble=True)
    out["SHIFT_REG"] = _box_symbol(
        "SHIFT_REG", "logic", 0.65, 0.60,
        [("din", "left", 0.7, "input"), ("clk", "left", 0.0, "input"),
         ("clr", "left", -0.7, "input"), ("q0", "right", 0.7, "output"),
         ("q1", "right", 0.25, "output"), ("q2", "right", -0.25, "output"),
         ("q3", "right", -0.7, "output")], "SRG4", "四位移位寄存器")
    out["BUS_XCVR"] = _box_symbol(
        "BUS_XCVR", "logic", 0.70, 0.70,
        [("a0", "left", 0.75, "bidirectional"), ("a1", "left", 0.25, "bidirectional"),
         ("a2", "left", -0.25, "bidirectional"), ("a3", "left", -0.75, "bidirectional"),
         ("b0", "right", 0.75, "bidirectional"), ("b1", "right", 0.25, "bidirectional"),
         ("b2", "right", -0.25, "bidirectional"), ("b3", "right", -0.75, "bidirectional"),
         ("dir", "bottom", -0.4, "input"), ("oe", "bottom", 0.4, "input")],
        "XCVR", "总线收发器")
    out["LEVEL_SHIFTER"] = _box_symbol(
        "LEVEL_SHIFTER", "logic", 0.55, 0.45,
        [("in", "left", 0.15, "input"), ("out", "right", 0.15, "output"),
         ("vcca", "top", 0.0, "power_in"), ("vccb", "bottom", 0.0, "power_in")],
        "LS", "电平转换器")
    out["CLK_DIV"] = _box_symbol(
        "CLK_DIV", "logic", 0.45, 0.35,
        [("clk", "left", 0.0, "input"), ("q", "right", 0.0, "output"),
         ("rst", "bottom", 0.0, "input")], "/2", "二分频器")
    mux_pins = [("d%d" % i, "left", 0.75 - 1.5 * i / 7.0, "input") for i in range(8)]
    mux_pins += [("s0", "bottom", -0.4, "input"), ("s1", "bottom", 0.0, "input"),
                 ("s2", "bottom", 0.4, "input"), ("y", "right", 0.0, "output")]
    out["MUX8"] = _box_symbol("MUX8", "logic", 0.70, 0.90, mux_pins, "MUX8", "八选一多路器")
    demux_pins = [("y%d" % i, "right", 0.75 - 1.5 * i / 7.0, "output") for i in range(8)]
    demux_pins += [("s0", "bottom", -0.4, "input"), ("s1", "bottom", 0.0, "input"),
                   ("s2", "bottom", 0.4, "input"), ("x", "left", 0.0, "input")]
    out["DEMUX"] = _box_symbol("DEMUX", "logic", 0.70, 0.90, demux_pins, "DEMUX", "解复用器")
    dec_pins = [("a%d" % i, "left", 0.6 - 0.6 * i, "input") for i in range(3)]
    dec_pins += [("y%d" % i, "right", 0.80 - 1.6 * i / 7.0, "output") for i in range(8)]
    out["DECODER_3_8"] = _box_symbol("DECODER_3_8", "logic", 0.75, 0.90, dec_pins,
                                     "3/8", "三线八线译码器")
    enc_pins = [("i%d" % i, "left", 0.80 - 1.6 * i / 7.0, "input") for i in range(8)]
    enc_pins += [("y%d" % i, "right", 0.4 - 0.4 * i, "output") for i in range(3)]
    out["ENCODER_8_3"] = _box_symbol("ENCODER_8_3", "logic", 0.75, 0.90, enc_pins,
                                     "8/3", "八线三线编码器")
    add_pins = [("a%d" % i, "left", 0.85 - 0.25 * i, "input") for i in range(4)]
    add_pins += [("b%d" % i, "left", -0.10 - 0.25 * i, "input") for i in range(4)]
    add_pins += [("cin", "bottom", -0.4, "input"), ("cout", "bottom", 0.4, "output")]
    add_pins += [("s%d" % i, "right", 0.6 - 0.4 * i, "output") for i in range(4)]
    out["ADD4"] = _box_symbol("ADD4", "logic", 0.70, 1.00, add_pins, "+", "四位加法器")
    return out


# ---------------------------------------------------------------------------
# block（4）
# ---------------------------------------------------------------------------
def _block() -> dict[str, SymbolSpec]:
    out = {}
    out["ADC"] = _box_symbol(
        "ADC", "block", 0.55, 0.40,
        [("in", "left", 0.0, "input"), ("clk", "bottom", 0.0, "input"),
         ("out", "right", 0.0, "output"), ("ref", "top", 0.0, "passive")],
        "ADC", "模数转换器")
    out["DAC"] = _box_symbol(
        "DAC", "block", 0.55, 0.40,
        [("in", "left", 0.0, "input"), ("clk", "bottom", 0.0, "input"),
         ("out", "right", 0.0, "output"), ("ref", "top", 0.0, "passive")],
        "DAC", "数模转换器")
    out["MCU"] = _box_symbol(
        "MCU", "block", 0.70, 0.60,
        [("vdd", "top", -0.4, "power_in"), ("gnd", "bottom", -0.4, "power_in"),
         ("reset", "left", 0.7, "input"), ("xtal", "left", 0.2, "input"),
         ("rxd", "left", -0.4, "input"), ("txd", "right", 0.7, "output"),
         ("p0", "right", 0.2, "bidirectional"), ("p1", "right", -0.4, "bidirectional")],
        "MCU", "微控制器")
    out["FPGA"] = _box_symbol(
        "FPGA", "block", 0.75, 0.65,
        [("vcc", "top", -0.5, "power_in"), ("gnd", "bottom", -0.5, "power_in"),
         ("clk", "left", 0.8, "input"), ("din", "left", 0.4, "input"),
         ("dout", "right", 0.8, "output"), ("io0", "right", 0.4, "bidirectional"),
         ("io1", "right", 0.0, "bidirectional"), ("io2", "right", -0.4, "bidirectional"),
         ("cfg", "left", -0.4, "input"), ("done", "right", -0.8, "output")],
        "FPGA", "现场可编程门阵列")
    return out


# ---------------------------------------------------------------------------
# connector（8）
# ---------------------------------------------------------------------------
def _connector() -> dict[str, SymbolSpec]:
    out = {}
    hdr = [("p%d" % (i + 1), "bottom", -0.75 + 1.5 * i / 7.0, "passive")
           for i in range(8)]
    out["HEADER_2X"] = _box_symbol("HEADER_2X", "connector", 0.60, 0.30, hdr,
                                   "2x4", "双排排针")
    spec = out["HEADER_2X"]
    body = list(spec.body)
    for pin in spec.pins:
        body.append(_poly([(pin["at"][0], -0.30), (pin["at"][0], pin["at"][1])]))
    out["HEADER_2X"] = _finish("HEADER_2X", "connector", body, spec.pins, spec.description)
    out["CONN_2P"] = _box_symbol("CONN_2P", "connector", 0.35, 0.22,
                                 [("1", "left", 0.0, "passive"),
                                  ("2", "right", 0.0, "passive")],
                                 "2P", "两芯连接器", label_size=0.42)
    out["CONN_4P"] = _box_symbol("CONN_4P", "connector", 0.45, 0.28,
                                 [("1", "left", 0.5, "passive"),
                                  ("2", "left", -0.5, "passive"),
                                  ("3", "right", 0.5, "passive"),
                                  ("4", "right", -0.5, "passive")],
                                 "4P", "四芯连接器", label_size=0.42)
    out["CONN_8P"] = _box_symbol(
        "CONN_8P", "connector", 0.50, 0.35,
        [("p%d" % (i + 1), "bottom", -0.75 + 1.5 * i / 7.0, "passive")
         for i in range(8)], "8P", "八芯连接器", label_size=0.42)
    spec = out["CONN_8P"]
    body = list(spec.body)
    for pin in spec.pins:
        body.append(_poly([(pin["at"][0], -0.35), (pin["at"][0], pin["at"][1])]))
    out["CONN_8P"] = _finish("CONN_8P", "connector", body, spec.pins, spec.description)
    loop = [_circle(0.0, 0.25, 0.12, 1.4), _poly([(0.0, 0.13), (0.0, -0.5)])]
    out["TEST_LOOP"] = _finish("TEST_LOOP", "connector", loop,
                               [_pin("1", 0.0, -0.5, "down", 1)], "测试环")
    banana = [_circle(0.0, 0.0, 0.18, 1.4), _poly([(-0.5, 0.0), (-0.18, 0.0)])]
    out["BANANA"] = _finish("BANANA", "connector", banana,
                            [_pin("1", -0.5, 0.0, "left", 1)], "香蕉插头")
    clip = [_poly([(-0.35, 0.18), (0.10, 0.18), (0.30, 0.10), (0.30, -0.10),
                   (0.10, -0.18), (-0.35, -0.18), (-0.35, 0.18)]),
            _poly([(-0.5, 0.0), (-0.35, 0.0)]),
            _circle(0.12, 0.0, 0.05, 1.0, True)]
    out["CROC_CLIP"] = _finish("CROC_CLIP", "connector", clip,
                               [_pin("1", -0.5, 0.0, "left", 1)], "鳄鱼夹")
    socket_body = [
        {"op": "polygon", "pts": [[-0.55, -0.22], [0.55, -0.22], [0.55, 0.22],
                                   [-0.55, 0.22], [-0.55, -0.22]], "width": 1.4},
        _poly([(-0.42, 0.22), (-0.32, 0.32), (-0.22, 0.22)]),
    ]
    socket_pins = []
    for idx in range(8):
        x = -0.45 + 0.9 * idx / 7.0
        socket_body.append(_poly([(x, -0.22), (x, -0.40)]))
        socket_pins.append(_pin("p%d" % (idx + 1), x, -0.40, "down", idx + 1))
    out["IC_SOCKET"] = _finish("IC_SOCKET", "connector", socket_body, socket_pins,
                               "IC 插座")
    return out


# ---------------------------------------------------------------------------
# power（7）
# ---------------------------------------------------------------------------
def _power_symbols() -> dict[str, SymbolSpec]:
    return {
        "VCC": _power("VCC", "VCC", "正电源 VCC"),
        "VDD": _power("VDD", "VDD", "正电源 VDD"),
        "VEE": _power("VEE", "VEE", "负电源 VEE"),
        "VSS": _power("VSS", "VSS", "负电源 VSS"),
        "AGND": _power("AGND", "AGND", "模拟地", ground=True),
        "DGND": _power("DGND", "DGND", "数字地", ground=True),
        "EARTH": _power("EARTH", "EARTH", "保护地", ground=True),
    }


# ---------------------------------------------------------------------------
# transducer（4）
# ---------------------------------------------------------------------------
def _transducer() -> dict[str, SymbolSpec]:
    out = {}
    buzzer = [_circle(0.0, 0.0, 0.35, 1.4),
              _poly([(-0.5, 0.0), (-0.35, 0.0)]),
              _poly([(0.35, 0.0), (0.5, 0.0)]),
              _poly([(-0.18, -0.18), (0.18, -0.18), (0.18, 0.18), (-0.18, 0.18),
                     (-0.18, -0.18)], 1.2)]
    out["BUZZER"] = _finish("BUZZER", "transducer", buzzer,
                            [_pin("1", -0.5, 0.0, "left", 1),
                             _pin("2", 0.5, 0.0, "right", 2)], "蜂鸣器")
    from .canonical import canonical_transistors
    _pt = canonical_transistors()["Q_photo"]
    import copy as _copy
    out["PHOTOTRANSISTOR"] = SymbolSpec(
        kind="PHOTOTRANSISTOR", klass="transducer",
        pins=_copy.deepcopy(_pt.pins), body=_copy.deepcopy(_pt.body),
        native=dict(_pt.native), bbox=list(_pt.bbox), texts=[],
        variants={}, capability="both", description="光电晶体管（受光箭头）",
        anchor_frame=_pt.anchor_frame)
    solar = [_poly([(-0.5, 0.0), (-0.18, 0.0)]),
             _poly([(-0.18, -0.20), (-0.18, 0.20)]),
             _poly([(0.10, -0.20), (0.10, 0.20)]),
             _poly([(0.10, 0.0), (0.5, 0.0)]),
             _poly([(0.30, 0.42), (0.05, 0.12)]),
             _arrow_head((0.30, 0.42), (0.05, 0.12), at=0.95, size=0.08),
             _poly([(0.44, 0.32), (0.19, 0.02)]),
             _arrow_head((0.44, 0.32), (0.19, 0.02), at=0.95, size=0.08)]
    out["SOLAR_CELL"] = _finish("SOLAR_CELL", "transducer", solar,
                                [_pin("1", -0.5, 0.0, "left", 1),
                                 _pin("2", 0.5, 0.0, "right", 2)], "太阳能电池")
    gauge = _rect_mid() + [_poly([(-0.30, -0.24), (0.30, 0.24)]),
                           _arrow_head((-0.30, -0.24), (0.30, 0.24), at=0.9, size=0.08)]
    out["STRAIN_GAUGE"] = _two("STRAIN_GAUGE", "transducer", gauge, "应变片")
    return out


# ---------------------------------------------------------------------------
# 总装
# ---------------------------------------------------------------------------
def build_extras() -> dict[str, SymbolSpec]:
    groups = (_passive(), _source(), _diodes(), _transistor(), _amplifier(),
              _logic(), _block(), _connector(), _power_symbols(), _transducer())
    out: dict[str, SymbolSpec] = {}
    for group in groups:
        for kind, spec in group.items():
            if kind in out:
                raise ValueError("duplicate extra symbol %r" % kind)
            out[kind] = spec
    expected = 96
    if len(out) != expected:
        raise ValueError("extras must be %d kinds, got %d" % (expected, len(out)))
    return out


__all__ = ["build_extras"]
