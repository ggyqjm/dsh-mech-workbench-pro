#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.6 §3.2：教科书对照校样图（docs/symbols-sheet.png）生成器。

铁律：校样 = **产品渲染链**（schematic_tikz.render：spec→parse→embed→emit→
tectonic→PNG；tikz 拒答的类按 auto 语义退 mpl——与产品路由一致）逐类单独
出图后拼版。**不许另写一套画法**——V5（嘴上矩形、代码 ieeestd）翻车的
根源就是校样与出图两套代码。中文名/依据取注册表 BRIEF_ZH / STD_REF 单源。

用法：python tools/make_symbol_sheet.py
产物：docs/symbols-sheet.png（≥1500px 宽）+ docs/symbols-sheet.json（格位清单，
      symbol_spec_cases 门与 docs/schematic-symbols.md 校验共用）。
"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tools"),
           os.path.join(ROOT, ".pylibs")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import schematic_tikz            # noqa: E402
import schematic_v2 as v2mod     # noqa: E402
import schematic_symbols as sym  # noqa: E402
from PIL import Image, ImageDraw, ImageFont, ImageChops  # noqa: E402

MARKERS = v2mod.MARKER_KINDS

OUT_PNG = os.path.join(ROOT, "docs", "symbols-sheet.png")
OUT_JSON = os.path.join(ROOT, "docs", "symbols-sheet.json")

_MARKER_HOST = {"netlist": [
    {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
    {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": "1k"},
    {"type": "__MK__", "name": "MK", "nodes": ["1"]}], "ground": "0"}
_PORT_HOST_OLD = {"netlist": [
    {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
    {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": "1k"},
    {"type": "Port", "name": "OUT", "nodes": ["1"]}], "ground": "0"}
_GROUND_HOST = {"netlist": [
    {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
    {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": "1k"}], "ground": "0"}
_SEMI = {"netlist": [{"type": "__T__", "name": "X1", "nodes": ["1", "2", "0"]}],
         "open_ports": True}
_GATE = {"netlist": [
    {"type": "__T__", "name": "X1",
     "pins": {"in1": "1", "in2": "2", "out": "3"}},
    {"type": "R", "name": "RL", "nodes": ["3", "0"], "value": "1k"}],
    "ground": "0"}
_GATE1 = {"netlist": [
    {"type": "__T__", "name": "X1", "pins": {"in": "1", "out": "2"}},
    {"type": "R", "name": "RL", "nodes": ["2", "0"], "value": "1k"}],
    "ground": "0"}
_PORT_HOST = {"netlist": [
    {"type": "AND", "name": "X1", "pins": {"in1": "1", "in2": "2", "out": "3"}},
    {"type": "Port", "name": "OUT", "nodes": ["3"]}], "open_ports": True}


def _pins_spec(kind, pins):
    return {"netlist": [{"type": kind, "name": "X1", "pins": pins}],
            "open_ports": True}


def _spec_for(kind):
    """kind → 最小可渲染 spec（与产品路径完全一致）。"""
    if kind in MARKERS:
        return json.loads(json.dumps(_MARKER_HOST).replace("__MK__", kind))
    if kind == "Port":
        # 端口标记的宿主要求块先布（grid 端口处理序），standalone 沿用
        # L1 口径仍报"无坐标"（grid 冻结）——校样格跳过，端口由 L1/G14
        # 金标准与 S0 结构断言覆盖。
        raise v2mod.V2Error("port 校样格跳过（grid 端口处理序限制）",
                            code="port_cell_skipped")
    if kind == "U":
        return {"netlist": [{"type": "U", "name": "X1",
                             "nodes": ["1", "2", "3"]}], "open_ports": True}
    if kind == "ground":
        return json.loads(json.dumps(_GROUND_HOST))
    if kind == "BRIDGE":
        return {"netlist": [
            {"type": "VAC", "name": "V1", "nodes": ["1", "0"], "value": "12"},
            {"type": "BRIDGE", "name": "B1", "nodes": ["1", "2", "3", "4"]},
            {"type": "C", "name": "C1", "nodes": ["2", "0"], "value": "100u"}]}
    if kind in ("E", "F", "H"):
        return {"netlist": [
            {"type": kind, "name": "X1", "nodes": ["2", "0"], "nc1": "1",
             "nc2": "0", "value": "1m"},
            {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
            {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": "1k"},
            {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": "1k"}]}
    if kind in ("Q_npn", "Q_pnp"):
        pol = "pnp" if kind == "Q_pnp" else "npn"
        return {"netlist": [{"type": "Q", "name": "X1", "polarity": pol,
                             "nodes": ["1", "2", "0"]}], "open_ports": True}
    if kind in ("M_nmos", "M_pmos"):
        pol = "pmos" if kind == "M_pmos" else "nmos"
        return {"netlist": [{"type": "M", "name": "X1", "polarity": pol,
                             "nodes": ["1", "2", "0"]}], "open_ports": True}
    if kind in ("J_njfet", "J_pjfet"):
        pol = "pjfet" if kind == "J_pjfet" else "njfet"
        return {"netlist": [{"type": "J", "name": "X1", "polarity": pol,
                             "nodes": ["1", "2", "0"]}], "open_ports": True}
    if kind in ("SCR", "TRIAC", "IGBT", "Q_photo", "M_nmos_d", "M_pmos_d",
                "Diff", "CMP", "MULT"):
        return json.loads(json.dumps(_SEMI).replace("__T__", kind.upper()))
    if kind in ("TRANSFORMER", "TRANSFORMER_RF"):
        return {"netlist": [{"type": kind.upper(), "name": "T1",
                             "nodes": ["1", "2", "3", "4"]}], "open_ports": True}
    if kind == "R_array":
        return {"netlist": [{"type": "R_ARRAY", "name": "RP1",
                             "nodes": ["1", "2", "3", "4", "5", "6", "7", "8"]}],
                "open_ports": True}
    if kind == "MIXER_RING":
        return {"netlist": [{"type": "MIXER_RING", "name": "X1",
                             "nodes": ["1", "2", "3"]}], "open_ports": True}
    if kind == "HEADER":
        return {"netlist": [{"type": "HEADER", "name": "J1",
                             "nodes": ["1", "2", "3", "4"]}], "open_ports": True}
    if kind in ("AND", "OR", "NAND", "NOR", "XOR", "XNOR"):
        spec = json.loads(json.dumps(_GATE).replace("__T__", kind))
        spec["open_ports"] = True
        return spec
    if kind in ("NOT", "BUFFER", "TRI"):
        spec = json.loads(json.dumps(_GATE1).replace("__T__", kind))
        spec["open_ports"] = True
        if kind == "TRI":
            spec["netlist"][0]["pins"] = {"in": "1", "out": "2", "en": "3"}
        return spec
    if kind == "DFF":
        return _pins_spec(kind, {"d": "1", "clk": "2", "q": "3", "qn": "4"})
    if kind == "JKFF":
        return _pins_spec(kind, {"j": "1", "k": "2", "clk": "3",
                                 "q": "4", "qn": "5"})
    if kind == "DLatch":
        return _pins_spec(kind, {"d": "1", "en": "2", "q": "3", "qn": "4"})
    if kind == "TFF":
        return _pins_spec(kind, {"t": "1", "clk": "2", "q": "3", "qn": "4"})
    if kind == "RS":
        return _pins_spec(kind, {"s": "1", "r": "2", "q": "3", "qn": "4"})
    if kind == "MUX":
        return _pins_spec(kind, {"d0": "1", "d1": "2", "s0": "3",
                                 "s1": "4", "y": "5"})
    if kind == "COUNTER":
        return _pins_spec(kind, {"clk": "1", "clr": "2", "q0": "3", "q1": "4"})
    if kind == "DEC":
        return _pins_spec(kind, {"d0": "1", "d1": "2", "d2": "3",
                                 "q0": "4", "q1": "5"})
    if kind == "ENC":
        return _pins_spec(kind, {"s0": "1", "s1": "2", "s2": "3",
                                 "q0": "4", "q1": "5"})
    if kind == "HA":
        return _pins_spec(kind, {"a": "1", "b": "2", "s": "3", "cout": "4"})
    if kind == "FA":
        return _pins_spec(kind, {"a": "1", "b": "2", "cin": "3",
                                 "s": "4", "cout": "5"})
    if kind == "SRG":
        return _pins_spec(kind, {"d": "1", "clk": "2", "clr": "3",
                                 "q0": "4", "q1": "5"})
    if kind in ("RAM", "MEM"):
        return _pins_spec(kind, {"addr": "1", "we": "2", "din": "3", "dout": "4"})
    if kind == "Block":
        return {"netlist": [{"type": "Block", "name": "A1",
                             "pins": {"in": "1", "out": "2"}},
                            {"type": "R", "name": "RL", "nodes": ["2", "0"],
                             "value": "1k"}], "open_ports": True}
    if kind == "Sum":
        return {"netlist": [{"type": "Sum", "name": "S1",
                             "pins": {"in1": "1", "in2": "2", "out": "3"},
                             "params": {"sign": "+-"}},
                            {"type": "R", "name": "RL", "nodes": ["3", "0"],
                             "value": "1k"}], "open_ports": True}
    if kind == "IC":
        return {"netlist": [{"type": "IC", "name": "U1",
                             "pins": {"in": "1", "out": "2", "gnd": "3",
                                      "vcc": "4"}, "params": {"type": "555"}},
                            {"type": "R", "name": "RL", "nodes": ["2", "0"],
                             "value": "1k"}], "open_ports": True}
    if kind == "Bus":
        return {"netlist": [{"type": "Bus", "name": "W1",
                             "pins": {"1": "1", "2": "2"}}],
                "open_ports": True}
    # v1.8.6：4/5 脚固定引脚块符号——显式 pins 映射 + 两侧独立负载，
    # 使校样格里四处端子都有落点（否则 grid 只有 2 脚宿主可用）。
    if kind in ("OPTO", "OTA", "HALL", "RELAY", "STEPPER"):
        pinmap = {
            "OPTO": {"A": "1", "K": "0", "C": "2", "E": "3"},
            "OTA": {"inp": "1", "inn": "0", "out": "2", "iabc": "3"},
            "HALL": {"vcc": "1", "gnd": "0", "out+": "2", "out-": "3"},
            "RELAY": {"coil+": "1", "coil-": "0", "com": "2", "no": "3",
                      "nc": "4"},
            "STEPPER": {"a": "1", "a'": "0", "b": "2", "b'": "3"},
        }[kind]
        out_node = "0" if kind == "OTA" else "3"
        netlist = [{"type": kind, "name": "X1", "pins": pinmap},
                   {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
                   {"type": "R", "name": "RL", "nodes": ["2", out_node],
                    "value": "1k"}]
        if kind == "RELAY":
            netlist.append({"type": "R", "name": "RNC", "nodes": ["4", "0"],
                            "value": "1k"})
        if kind == "OTA":
            # 偏置端 Iabc 必须有着落，否则开路端会走斜线引线（grid 拒绝）
            netlist.append({"type": "R", "name": "RB", "nodes": ["3", "0"],
                            "value": "1k"})
        return {"netlist": netlist, "open_ports": True}
    value = "10m" if kind in ("L", "L_var", "L_core") else "5"
    # 串联宿主：X1 必须独占一条支路（2-0）。旧写法把 X1 与 V1 并联在 1-0 上，
    # 两符号落在同两点 → 后画的 V（白底圆）盖住 X1，校样与 S1 全部看的是 V。
    # v1.7.6 修正（本轮我复核发现：I 与 V 的墨迹曾逐点相同）。
    return {"netlist": [{"type": "V", "name": "V1", "nodes": ["1", "0"],
                         "value": "5"},
                        {"type": "R", "name": "R1", "nodes": ["1", "2"],
                         "value": "1k"},
                        {"type": kind, "name": "X1", "nodes": ["2", "0"],
                         "value": value}]}


def render_cell(kind, out_dir):
    """单类渲染（产品链）；返回 (png_path, backend)。"""
    spec = _spec_for(kind)
    spec["out"] = out_dir + "/" + kind + ".png"
    backend = "circuitikz"
    try:
        res = schematic_tikz.render(spec)
        if not res.get("ok"):
            raise schematic_v2.V2Error("render not ok")
    except v2mod.V2Error as exc:
        if exc.code != "kind_unsupported":
            raise
        res = v2mod.render(spec)
        backend = "mpl-grid"
    return spec["out"], backend


def _crop(im, pad=14):
    bg = Image.new(im.mode, im.size, (255, 255, 255))
    diff = ImageChops.difference(im, bg)
    box = diff.getbbox()
    if not box:
        return im
    x0, y0, x1, y1 = box
    return im.crop((max(0, x0 - pad), max(0, y0 - pad),
                    min(im.width, x1 + pad), min(im.height, y1 + pad)))


def _fit(im, cell_px):
    w, h = im.size
    scale = min(cell_px / w, cell_px / h)
    return im.resize((max(1, int(w * scale)), max(1, int(h * scale))),
                     Image.LANCZOS)


def _load_fonts():
    base = os.environ.get("WINDIR") or "C:/Windows"
    path = os.path.join(base, "Fonts", "msyh.ttc")
    try:
        return (ImageFont.truetype(path, 22), ImageFont.truetype(path, 15))
    except Exception:
        return (ImageFont.load_default(), ImageFont.load_default())


def main():
    kinds = [k for k in sym.REGISTRY
             if k not in sym.P1_SLOTS and k in sym.BRIEF_ZH]
    kinds.sort(key=lambda k: (0 if k in MARKERS else 1, k))
    os.chdir(ROOT)
    os.makedirs("test/out/v176-sheet", exist_ok=True)
    os.makedirs("docs", exist_ok=True)
    cols, cell_px, cap_h, margin = 6, 400, 64, 10
    rows = (len(kinds) + cols - 1) // cols
    width = cols * (cell_px + margin) + margin
    height = rows * (cell_px + cap_h + margin) + margin
    sheet = Image.new("RGB", (width, height), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)
    f_name, f_ref = _load_fonts()
    manifest = []
    for idx, kind in enumerate(kinds):
        col, row = idx % cols, idx // cols
        x0 = margin + col * (cell_px + margin)
        y0 = margin + row * (cell_px + cap_h + margin)
        backend, note = "-", ""
        try:
            png, backend = render_cell(kind, "test/out/v176-sheet")
            im = _fit(_crop(Image.open(png).convert("RGB")), cell_px)
            sheet.paste(im, (x0 + (cell_px - im.width) // 2,
                             y0 + (cell_px - im.height) // 2))
        except v2mod.V2Error as exc:
            if exc.code == "port_cell_skipped":
                manifest.append({"kind": kind, "brief": sym.BRIEF_ZH.get(kind, kind),
                                 "std_ref": sym.STD_REF.get(kind, ""),
                                 "col": col, "row": row, "backend": "skip",
                                 "error": ""})
                print(kind, "skip（L1/G14 覆盖）")
                continue
            note = type(exc).__name__ + ": " + str(exc)[:60]
            draw.rectangle([x0, y0, x0 + cell_px, y0 + cell_px],
                           outline=(200, 60, 60))
            draw.text((x0 + 10, y0 + 10), note, fill=(180, 30, 30), font=f_ref)
        name = sym.BRIEF_ZH.get(kind, kind)
        ref = sym.STD_REF.get(kind, "")
        draw.rectangle([x0, y0, x0 + cell_px, y0 + cell_px],
                       outline=(120, 120, 120))
        draw.text((x0 + 6, y0 + cell_px + 6), name, fill=(20, 20, 20),
                  font=f_name)
        draw.text((x0 + 6, y0 + cell_px + 34), ref[:26], fill=(90, 90, 90),
                  font=f_ref)
        manifest.append({"kind": kind, "brief": name, "std_ref": ref,
                         "col": col, "row": row, "backend": backend,
                         "error": note})
        print(kind, note or backend)
    sheet.save(OUT_PNG)
    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump({"png": "docs/symbols-sheet.png", "cols": cols,
                   "cell": cell_px, "rows": rows, "cells": manifest},
                  fh, ensure_ascii=False, indent=1)
    bad = [m for m in manifest if m["error"]]
    print("sheet: %d 类 %d 格 -> docs/symbols-sheet.png（失败 %d）"
          % (len(kinds), len(manifest), len(bad)))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
