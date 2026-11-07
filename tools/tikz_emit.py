#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-2 tikz_emit：geom.json → circuitikz .tex。

只翻译，不做任何布局/美术决策。坐标由引擎（schematic_grid）提供。
输入：drawing dict（embed() 返回值）或 geom.json 路径。
输出：TikZ 源码字符串。
"""
import json
import math

# ---------------------------------------------------------------------------
# 元件类型 → circuitikz 映射表（§4.1）
# ---------------------------------------------------------------------------
# 2 端元件：to[type, l=位号, a=数值]
_TO_MAP = {
    "R": "R", "R_pot": "vR", "R_var": "vR",
    "C": "C", "C_pol": "cC", "C_var": "vC",
    "L": "cute inductor", "L_core": "cute inductor",
    "D": "D", "D_zener": "zD", "D_schottky": "sD", "D_led": "leD",
    "V": "V", "VAC": "sV",
    "I": "I",
    "SW": "switch", "SW_push": "switch",
    "FUSE": "fuse", "LAMP": "lamp",
    "BRIDGE": "bridge",
}
# 三端/多端：\node[type]
_NODE_MAP = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
    "U": "op amp",
}
# 块/IC
_BLOCK_NODE_MAP = {
    "IC": "dipchip", "Block": "rectangle", "Sum": "circle",
}
# 门电路（ieeestd 矩形国标）
_GATE_MAP = {
    "AND": "ieeestd and port", "NAND": "ieeestd nand port",
    "OR": "ieeestd or port", "NOR": "ieeestd nor port",
    "XOR": "ieeestd xor port", "XNOR": "ieeestd xnor port",
    "NOT": "ieeestd not port", "BUFFER": "ieeestd buffer port",
}
# 线端子引脚名
_TERM_PINS = {
    "Q_npn": ("B", "C", "E"), "Q_pnp": ("B", "C", "E"),
    "M_nmos": ("G", "D", "S"), "M_pmos": ("G", "D", "S"),
    "J_njfet": ("G", "D", "S"), "J_pjfet": ("G", "D", "S"),
    "U": ("in1", "in2", "out"),
}
# 单位排版（§2 坑 3：不用 siunitx，用 \mathrm{}）
_UNIT_TEX = {"R": "\\Omega", "C": "F", "L": "H",
             "V": "V", "VAC": "V", "I": "A"}
# 电阻单位特殊：kΩ/MΩ 需要 k\Omega
def _fmt_value(value, etype):
    """fmt_si 值 → TeX 数学模式字符串。"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return "$%s\\,\\mathrm{%s}$" % (_fmt_num(value), _UNIT_TEX.get(etype, ""))
    # 字符串（如 "10k"、"3.3k"、"12V"）——已在解析时转 float，直接用
    return "$%s\\,\\mathrm{%s}$" % (_fmt_num(float(value)), _UNIT_TEX.get(etype, ""))


def _fmt_num(v):
    """数值 → SI 工程计数（k/M/μ/m，去尾零）。"""
    av = abs(v)
    if av >= 1e6:
        s = "%g" % (v / 1e6)
    elif av >= 1e3:
        s = "%g" % (v / 1e3)
    elif av >= 1:
        s = "%g" % v
    elif av >= 1e-3:
        s = "%g" % (v / 1e-3)
    elif av >= 1e-6:
        s = "%g" % (v / 1e-6)
    else:
        s = "%g" % v
    return s


def _fmt_si_label(value, etype):
    """值+单位 → circuitikz a={} 标签（SI 前缀在 \\mathrm{} 内）。

    1e-5 F → $10\\,\\mathrm{\\mu F}$
    3300 Ω → $3.3\\,\\mathrm{k\\Omega}$
    """
    if value is None:
        return None
    av = abs(value)
    unit = _UNIT_TEX.get(etype, "")
    # SI 前缀（TeX 内表示）
    if av >= 1e6:
        prefix, scale = "M", 1e6
    elif av >= 1e3:
        prefix, scale = "k", 1e3
    elif av >= 1:
        prefix, scale = "", 1.0
    elif av >= 1e-3:
        prefix, scale = "m", 1e-3
    elif av >= 1e-6:
        prefix, scale = "\\mu ", 1e-6
    elif av >= 1e-9:
        prefix, scale = "n", 1e-9
    else:
        prefix, scale = "", 1.0
    scaled = value / scale
    if scaled == int(scaled):
        num = "%d" % int(scaled)
    else:
        num = "%g" % scaled
    if not unit:
        return "$%s$" % num
    return "$%s\\,\\mathrm{%s%s}$" % (num, prefix, unit)


def _tex_escape(s):
    """位号 → TeX 下标（R1→R_{1}，RC→R_{C}，VCC→V_{CC}）。"""
    import re
    # 字母+数字：R1→R_{1}，C2→C_{2}
    m = re.match(r"^([A-Za-z]+)(\d+)$", s)
    if m:
        return "$%s_{%s}$" % (m.group(1), m.group(2))
    # 全字母
    m2 = re.match(r"^([A-Za-z]+)$", s)
    if m2:
        prefix = m2.group(1)
        if prefix in ("GND", "GND"):
            return "$\\mathrm{GND}$"
        # 电源轨名保持整体
        if prefix in ("VCC", "VDD", "VEE", "VSS", "Vin", "Vout", "VREF"):
            return "$%s$" % prefix
        # 设计器前缀 + 类型字母：RC→R_{C}，RE→R_{E}，RL→R_{L}
        if len(prefix) >= 2 and prefix[0] in "RCLVIDQM":
            return "$%s_{%s}$" % (prefix[0], prefix[1:])
        return "$%s$" % prefix
    return "$%s$" % s


def _flip_y(y):
    """引擎 y 向下（行号）→ TikZ y 向上。"""
    return -float(y)


def _fmt_pt(x, y):
    return "(%.4f, %.4f)" % (float(x), _flip_y(y))


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
_TERM_ANCHOR = {
    "B": "B", "C": "C", "E": "E",
    "G": "G", "D": "D", "S": "S",
    "in1": "-", "in2": "+", "out": "out",
}
_BLOCK_ANCHOR = {
    "in": "pin 1", "out": "pin 2", "gnd": "pin 3",
    "vcc": "pin 4", "rst": "pin 5", "dis": "pin 6",
    "trg": "pin 7", "thr": "pin 8", "cv": "pin 9",
    "in1": "in 1", "in2": "in 2", "d0": "d0", "d1": "d1",
    "d2": "d2", "d3": "d3", "s0": "s0", "s1": "s1",
    "y": "y", "out1": "out 1", "out2": "out 2",
    "clk": "clk", "clr": "clr", "q": "q", "qn": "qn",
}


def emit_tikz(drawing, spec=None):
    """从 embed() 的 drawing dict 生成 TikZ 源码。

    drawing: schematic_grid.embed() 的返回值（或 geom.json 解析后的 dict）。
    spec: 原始 spec dict（取 size_cm 等）。
    返回 .tex 文件内容字符串。
    """
    spec = spec or {}
    devices = drawing.get("devices", [])
    blocks = drawing.get("blocks", [])
    wires = drawing.get("wires", [])
    nodes_pos = drawing.get("nodes", {})
    opens = drawing.get("opens", [])
    ports = drawing.get("ports", [])
    supply = drawing.get("supply")
    ground = drawing.get("ground")
    use_top_rail = drawing.get("use_top_rail", False)
    supply_row = drawing.get("supply_row", 0)
    gnd_row = drawing.get("gnd_row", 4)

    # 计算画布范围（格）
    all_x, all_y = [], []
    for pos in nodes_pos.values():
        all_x.append(pos[0])
        all_y.append(pos[1])
    for dev in devices:
        r = dev["body_rect"]
        all_x.extend((r[0], r[2]))
        all_y.extend((r[1], r[3]))
    for pts, _, _ in wires:
        for p in pts:
            all_x.append(p[0])
            all_y.append(p[1])
    if not all_x:
        return "% empty drawing"

    x0, x1 = min(all_x) - 1, max(all_x) + 1
    y0, y1 = min(all_y) - 1, max(all_y) + 1
    w_cells = x1 - x0
    h_cells = y1 - y0

    # 物理尺寸
    size_cm = min(10.0, max(9.0, float(spec.get("size_cm") or 9.0)))
    cell_cm = min(1.0, size_cm / max(w_cells, 1e-6), 8.0 / max(h_cells, 1e-6))
    cell_cm = max(cell_cm, 0.35)

    # 收集已由 to[] 覆盖的引脚坐标（避免重复画线）
    dev_pin_set = set()
    for dev in devices:
        for pin in dev["pins"]:
            dev_pin_set.add((round(pin[0], 3), round(pin[1], 3)))

    lines = []
    lines.append("\\documentclass[border=2pt]{standalone}")
    lines.append("\\usepackage[european]{circuitikz}")
    lines.append("\\begin{document}")
    lines.append("\\scalebox{1.0000}{%%")
    lines.append("\\begin{circuitikz}[x=1cm,y=1cm]")
    lines.append("  \\ctikzset{bipoles/length=1cm}")
    lines.append("  %% x range: %.1f to %.1f (%d cells)" % (x0, x1, w_cells))

    # ---- 2 端元件（to[] 语法）----
    # 按设备分组：同一设备的两个引脚连一条 to[] 线
    for dev in devices:
        kind = dev["kind"]
        name = dev["name"]
        pins = dev["pins"]
        etype = dev["type"]
        value = dev.get("value")

        if len(pins) < 2:
            continue
        p1, p2 = pins[0], pins[1]
        pt1 = _fmt_pt(p1[0], p1[1])
        pt2 = _fmt_pt(p2[0], p2[1])

        # to[] 映射
        to_type = _TO_MAP.get(etype)
        if to_type:
            label = _tex_escape(name)
            val = _fmt_si_label(value, etype)
            if val:
                lines.append("  \\draw %s to[%s, l=%s, a=%s] %s;"
                             % (pt1, to_type, label, val, pt2))
            else:
                lines.append("  \\draw %s to[%s, l=%s] %s;"
                             % (pt1, to_type, label, pt2))
            continue

        # 三端/多端器件（node 语法）
        node_type = _NODE_MAP.get(kind)
        if node_type:
            bc = dev["body_center"]
            dev_id = name.replace(".", "_")
            lines.append("  \\node[%s] (%s) at %s {};" % (node_type, dev_id, _fmt_pt(bc[0], bc[1])))
            # 端子引脚连线
            term_names = _TERM_PINS.get(kind, ("1", "2", "3"))
            for idx, tname in enumerate(term_names):
                if idx < len(pins):
                    pin_pt = _fmt_pt(pins[idx][0], pins[idx][1])
                    anchor = _TERM_ANCHOR.get(tname, tname)
                    lines.append("  \\draw %s -- (%s.%s);"
                                 % (pin_pt, dev_id, anchor))
            continue

        # 未知类型 → 拒绝
        lines.append("  %% UNSUPPORTED: %s type=%s" % (name, etype))

    # ---- 块（IC/门/Sum 等）----
    for blk in blocks:
        bname = blk["name"].replace(".", "_")
        bkind = blk["kind"]
        btype = blk["type"]
        rect = blk["rect"]
        terminals = blk.get("terminals", {})
        node_map = blk.get("node_map", {})
        bc = ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)

        # 三端器件块（Q/M/J/U）→ \node[npn/pnp/nmos/op amp]
        node_type = None
        term_anchor = {}
        if btype == "Q":
            polarity = blk.get("params", {}).get("polarity", "npn")
            node_type = "pnp" if polarity == "pnp" else "npn"
            term_anchor = {"B": "B", "C": "C", "E": "E"}
        elif btype == "M":
            polarity = blk.get("params", {}).get("polarity", "nmos")
            node_type = "pmos" if polarity == "pmos" else "nmos"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
        elif btype == "J":
            node_type = "njfet"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
        elif btype in ("U", "OPAMP"):
            node_type = "op amp"
            term_anchor = {"in1": "-", "in2": "+", "out": "out"}

        if node_type:
            lines.append("  \\node[%s] (%s) at %s {};"
                         % (node_type, bname, _fmt_pt(bc[0], bc[1])))
            for tname, tpos in terminals.items():
                node = node_map.get(tname)
                pin_pt = _fmt_pt(tpos[0], tpos[1])
                anchor = term_anchor.get(tname, tname)
                lines.append("  \\draw %s -- (%s.%s);" % (pin_pt, bname, anchor))
            continue

        # 门电路 → ieeestd
        gate_type = _GATE_MAP.get(btype)
        if gate_type:
            lines.append("  \\node[%s] (%s) at %s {};" % (gate_type, bname, _fmt_pt(bc[0], bc[1])))
        elif btype == "IC":
            params = blk.get("params", {})
            label = params.get("label", bname)
            npins = len(terminals)
            lines.append("  \\node[dipchip, num pins=%d, hide numbers] (%s) at %s {%s};"
                         % (max(npins, 4), bname, _fmt_pt(bc[0], bc[1]), label))
        elif btype in ("Block", "SUM"):
            lines.append("  \\node[rectangle, draw, minimum width=1cm, minimum height=0.7cm] "
                         "(%s) at %s {%s};" % (bname, _fmt_pt(bc[0], bc[1]), bname))
        else:
            lines.append("  \\node[rectangle, draw, minimum width=1cm] (%s) at %s {%s};"
                         % (bname, _fmt_pt(bc[0], bc[1]), bname))

        # 端子连线
        for tname, tpos in terminals.items():
            node = node_map.get(tname)
            pin_pt = _fmt_pt(tpos[0], tpos[1])
            anchor = _BLOCK_ANCHOR.get(tname, tname)
            lines.append("  \\draw %s -- (%s.%s);" % (pin_pt, bname, anchor))

    # ---- 地符号 ----
    if ground and ground in nodes_pos:
        gx, gy = nodes_pos[ground]
        lines.append("  \\draw %s node[ground]{};" % _fmt_pt(gx, _flip_y(gy) - 0.5))

    # ---- 走线（去掉已被 to[] 覆盖的部分，只画结点间连线）----
    # 按 net 分组，将连续线段合并成 polyline
    net_paths = {}
    for pts, net, owner in wires:
        if net is None:
            net_key = "_anon"
        else:
            net_key = str(net)
        if net_key not in net_paths:
            net_paths[net_key] = []
        net_paths[net_key].append((pts, owner))

    for net_key, path_list in sorted(net_paths.items()):
        for pts, owner in path_list:
            if len(pts) < 2:
                continue
            # 检查是否已被 to[] 覆盖（两端都在设备引脚上）
            p_start = (round(pts[0][0], 3), round(pts[0][1], 3))
            p_end = (round(pts[-1][0], 3), round(pts[-1][1], 3))
            if p_start in dev_pin_set and p_end in dev_pin_set:
                continue  # 已由 to[] 覆盖
            coords = " -- ".join(_fmt_pt(p[0], p[1]) for p in pts)
            lines.append("  \\draw %s;" % coords)

    # ---- 结点圆点（≥3 支）----
    # 从引擎的 dots 数据取
    dots = drawing.get("_junction_dots", [])
    # 如果没有预计算，从 wires 推算
    if not dots:
        from collections import Counter
        endpoint_count = {}
        for pts, net, owner in wires:
            for p in (pts[0], pts[-1]):
                k = (round(p[0], 3), round(p[1], 3))
                endpoint_count[k] = endpoint_count.get(k, 0) + 1
        for k, count in endpoint_count.items():
            if count >= 3:
                dots.append({"x": k[0], "y": k[1]})
    for dot in dots:
        lines.append("  \\filldraw %s circle[radius=1.6pt];" % _fmt_pt(dot["x"], dot["y"]))

    # ---- 端口（开路端子）----
    for port in ports:
        x, row = port["pos"]
        pname = port.get("name", "")
        if pname and pname[0].isalpha():
            lines.append("  \\draw %s node[ocirc]{};" % _fmt_pt(x, row))
            label = _tex_escape(pname)
            lines.append("  \\node[anchor=east] at %s {%s};" % (_fmt_pt(x - 0.3, row), label))

    lines.append("\\end{circuitikz}}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n"


# 端子锚名映射（engine pin name → circuitikz anchor）
_TERM_ANCHOR = {
    "B": "B", "C": "C", "E": "E",
    "G": "G", "D": "D", "S": "S",
    "in1": "-", "in2": "+", "out": "out",
}
_BLOCK_ANCHOR = {
    "in": "pin 1", "out": "pin 2", "gnd": "pin 3",
    "vcc": "pin 4", "rst": "pin 5", "dis": "pin 6",
    "trg": "pin 7", "thr": "pin 8", "cv": "pin 9",
    "in1": "in 1", "in2": "in 2", "d0": "d0", "d1": "d1",
    "d2": "d2", "d3": "d3", "s0": "s0", "s1": "s1",
    "y": "y", "out1": "out 1", "out2": "out 2",
    "clk": "clk", "clr": "clr", "q": "q", "qn": "qn",
}


def emit_from_geom_json(geom_path, spec=None):
    """从 geom.json 文件生成 TikZ。"""
    with open(geom_path, "r", encoding="utf-8") as f:
        geom = json.load(f)
    return emit_tikz(geom, spec)
