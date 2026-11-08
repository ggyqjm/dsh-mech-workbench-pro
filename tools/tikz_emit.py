#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-3 tikz_emit：geom → circuitikz .tex。

只翻译，不做任何布局/美术决策。坐标由引擎（schematic_grid）提供。
输入：drawing dict（embed() 返回值）或 geom.json 路径。
输出：TikZ 源码字符串。

B19-3 修补令修复点：
  P0-2  唯一 y 翻转出口 to_tikz()：element / wire / node / ground /
        port / dot / label 一律走它，任何分支不得自算坐标。
  P0-1  wires 全量画出：轨（supply/gnd taps 连续段，与 mpl draw()
        同口径）、地符号挂线，一条不少；重复折线去重。
  P1-2  位号统一 l=、数值统一 a=，不手写 \\node 摆位号。
  P2    bbox 干净化：坐标范围只由真实图元决定（ground 经 to_tikz，
        不再双翻撑爆画布）。
"""
import json
import re

# ---------------------------------------------------------------------------
# 元件类型 → circuitikz 映射表
# ---------------------------------------------------------------------------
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
_NODE_MAP = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
    "U": "op amp",
}
_BLOCK_NODE_MAP = {
    "IC": "dipchip", "Block": "rectangle", "Sum": "circle",
}
_GATE_MAP = {
    "AND": "ieeestd and port", "NAND": "ieeestd nand port",
    "OR": "ieeestd or port", "NOR": "ieeestd nor port",
    "XOR": "ieeestd xor port", "XNOR": "ieeestd xnor port",
    "NOT": "ieeestd not port", "BUFFER": "ieeestd buffer port",
}
_TERM_PINS = {
    "Q_npn": ("B", "C", "E"), "Q_pnp": ("B", "C", "E"),
    "M_nmos": ("G", "D", "S"), "M_pmos": ("G", "D", "S"),
    "J_njfet": ("G", "D", "S"), "J_pjfet": ("G", "D", "S"),
    "U": ("in1", "in2", "out"),
}
_UNIT_TEX = {"R": "\\Omega", "C": "F", "L": "H",
             "V": "V", "VAC": "V", "I": "A"}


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
    """值+单位 → circuitikz a={} 标签（SI 前缀在 \\mathrm{} 内）。"""
    if value is None:
        return None
    av = abs(value)
    unit = _UNIT_TEX.get(etype, "")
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
    """位号 → TeX 下标（R1→R_{1}，RC→R_{C}，VCC→V_{CC} 除外）。"""
    m = re.match(r"^([A-Za-z]+)(\d+)$", s)
    if m:
        return "$%s_{%s}$" % (m.group(1), m.group(2))
    m2 = re.match(r"^([A-Za-z]+)$", s)
    if m2:
        prefix = m2.group(1)
        if prefix in ("GND",):
            return "$\\mathrm{GND}$"
        if prefix in ("VCC", "VDD", "VEE", "VSS", "Vin", "Vout", "VREF"):
            return "$%s$" % prefix
        if len(prefix) >= 2 and prefix[0] in "RCLVIDQM":
            return "$%s_{%s}$" % (prefix[0], prefix[1:])
        return "$%s$" % prefix
    return "$%s$" % s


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


def _dedupe_wires(wires):
    """重复折线去重（桥式 drawing 里同一引线可能登记两次）。"""
    seen = set()
    out = []
    for pts, net, owner in wires or []:
        key = (tuple((round(p[0], 3), round(p[1], 3)) for p in pts),
               str(net))
        if key in seen:
            continue
        seen.add(key)
        out.append((pts, net, owner))
    return out


def _rail_runs(drawing):
    """轨与地挂线（P0-1）：与 mpl draw() 同口径，从 taps 重建。

    返回 (runs, ground_hook)：
      runs        [(pts, net, owner)]  含 supply/gnd 轨连续段与地挂线
      ground_hook (x_t, y_t, x_s, y_s) 地符号：挂点 → 符号顶
    """
    runs = []
    hook = None
    dia = drawing.get("diamond")
    br = drawing.get("bridge")
    if dia:
        # 菱形模板：轨已在 wires 里，模板给出挂点
        hook = tuple(drawing.get("ground_hook") or (0.0, 4.5, 0.0, 5.0))
        return runs, hook
    if br:
        row_t, row_d = br["row_t"], br["row_d"]
        for row, key, net in ((row_t, "taps_t", br["rp"]),
                              (row_d, "taps_d", br["rm"])):
            xs = sorted(set(br.get(key) or []))
            for idx in range(len(xs) - 1):
                runs.append(([(xs[idx], row), (xs[idx + 1], row)],
                             net, "rail"))
        if drawing.get("ground") and drawing["ground"] == br.get("j0"):
            hook = (0.0, row_d + 0.5, 0.0, row_d + 1.0)
        return runs, hook
    srow = drawing.get("supply_row")
    if drawing.get("supply") and srow is not None:
        xs = sorted({p[0] for p in drawing.get("supply_taps") or []})
        for idx in range(len(xs) - 1):
            runs.append(([(xs[idx], srow), (xs[idx + 1], srow)],
                         drawing["supply"], "rail"))
    grow = drawing.get("gnd_row")
    if drawing.get("gnd_taps") and grow is not None:
        xs = sorted({p[0] for p in drawing["gnd_taps"]})
        for idx in range(len(xs) - 1):
            runs.append(([(xs[idx], grow), (xs[idx + 1], grow)],
                         drawing["ground"], "rail"))
        if drawing.get("ground"):
            hook = (xs[0], grow, xs[0], grow + 0.5)
    return runs, hook


def emit_tikz(drawing, spec=None):
    """从 embed() 的 drawing dict 生成 TikZ 源码。"""
    spec = spec or {}
    devices = drawing.get("devices", [])
    blocks = drawing.get("blocks", [])
    wires = _dedupe_wires(drawing.get("wires", []))
    nodes_pos = drawing.get("nodes", {})
    opens = drawing.get("opens", [])
    ports = drawing.get("ports", [])
    ground = drawing.get("ground")

    rail_runs, ground_hook = _rail_runs(drawing)
    all_runs = list(wires) + list(rail_runs)
    if ground_hook:
        x_t, y_t, x_s, y_s = ground_hook
        all_runs.append(([(x_t, y_t), (x_s, y_s)], ground, "gnd"))

    # ---- 唯一坐标出口（P0-2）----
    xs_all, ys_all = [], []
    for pts, _net, _owner in all_runs:
        for p in pts:
            xs_all.append(p[0])
            ys_all.append(p[1])
    for dev in devices:
        for pin in dev["pins"]:
            xs_all.append(pin[0])
            ys_all.append(pin[1])
        r = dev["body_rect"]
        xs_all.extend((r[0], r[2]))
        ys_all.extend((r[1], r[3]))
    for blk in blocks:
        r = blk["rect"]
        xs_all.extend((r[0], r[2]))
        ys_all.extend((r[1], r[3]))
        for tpos in blk.get("terminals", {}).values():
            xs_all.append(tpos[0])
            ys_all.append(tpos[1])
    for pos in nodes_pos.values():
        xs_all.append(pos[0])
        ys_all.append(pos[1])
    for op in opens:
        xs_all.append(op["pos"][0])
        ys_all.append(op["pos"][1])
    for port in ports:
        xs_all.append(port["pos"][0])
        ys_all.append(port["pos"][1])
    if ground_hook:
        xs_all.extend((ground_hook[0], ground_hook[2]))
        ys_all.extend((ground_hook[1], ground_hook[3]))
    if not xs_all:
        return "% empty drawing"
    x0, y0 = min(xs_all), min(ys_all)

    def to_tikz(x, y):
        """唯一出口：engine(向下行号) → tikz(y 向上)。全类型通用。"""
        return (x - x0, (y - y0) * -1.0)

    def PT(p):
        t = to_tikz(p[0], p[1])
        return "(%.4f, %.4f)" % t

    lines = []
    lines.append("\\documentclass[border=2pt]{standalone}")
    lines.append("\\usepackage[european]{circuitikz}")
    lines.append("\\begin{document}")
    lines.append("\\scalebox{1.0000}{%%")
    lines.append("\\begin{circuitikz}[x=1cm,y=1cm]")
    lines.append("  \\ctikzset{bipoles/length=1cm}")

    # ---- 走线 + 轨（P0-1：全量）----
    # 引脚 → 器件名集合：仅当折线两端属于**同一**器件（to[] 已覆盖本体）
    # 才跳过；跨器件的引脚-引脚连线是真实导线，必须画。
    dev_pin_map = {}
    for dev in devices:
        for pin in dev["pins"]:
            dev_pin_map.setdefault((round(pin[0], 3), round(pin[1], 3)),
                                   set()).add(dev["name"])
    for pts, net, _owner in all_runs:
        if len(pts) < 2:
            continue
        p_start = (round(pts[0][0], 3), round(pts[0][1], 3))
        p_end = (round(pts[-1][0], 3), round(pts[-1][1], 3))
        if (len(pts) == 2 and p_start in dev_pin_map and p_end in dev_pin_map
                and dev_pin_map[p_start] & dev_pin_map[p_end]):
            continue  # 同一器件两引脚之间的折线：to[] 已覆盖
        coords = " -- ".join(PT(p) for p in pts)
        lines.append("  \\draw %s;" % coords)

    # ---- 2 端元件（to[] 语法；P1-2：位号 l=、数值 a=）----
    for dev in devices:
        kind = dev["kind"]
        name = dev["name"]
        pins = dev["pins"]
        etype = dev["type"]
        value = dev.get("value")
        if len(pins) < 2:
            continue
        p1, p2 = pins[0], pins[1]
        # 电压源符号竖直对称：自下而上画（engine y 向下：从大 y 到小 y），
        # l= 翻到外侧、a= 翻到右侧，避免位号压到右侧电路
        # （G1/G17 的 VCC ↔ 输入端子）。
        if etype in ("V", "VAC") and p1[0] == p2[0] and p1[1] < p2[1]:
            p1, p2 = p2, p1
        to_type = _TO_MAP.get(etype)
        if to_type:
            label = _tex_escape(name)
            val = _fmt_si_label(value, etype)
            if val:
                lines.append("  \\draw %s to[%s, l=%s, a=%s] %s;"
                             % (PT(p1), to_type, label, val, PT(p2)))
            else:
                lines.append("  \\draw %s to[%s, l=%s] %s;"
                             % (PT(p1), to_type, label, PT(p2)))
            continue
        node_type = _NODE_MAP.get(kind)
        if node_type:
            bc = dev["body_center"]
            dev_id = name.replace(".", "_")
            lines.append("  \\node[%s] (%s) at %s {};"
                         % (node_type, dev_id, PT(bc)))
            term_names = _TERM_PINS.get(kind, ("1", "2", "3"))
            for idx, tname in enumerate(term_names):
                if idx < len(pins):
                    lines.append("  \\draw %s -- (%s.%s);"
                                 % (PT(pins[idx]), dev_id,
                                    _TERM_ANCHOR.get(tname, tname)))
            continue
        lines.append("  %% UNSUPPORTED: %s type=%s" % (name, etype))

    # ---- 块（IC/门/Sum/Q/U）----
    for blk in blocks:
        bname = blk["name"].replace(".", "_")
        btype = blk["type"]
        rect = blk["rect"]
        terminals = blk.get("terminals", {})
        node_map = blk.get("node_map", {})
        bc = ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0)
        node_type = None
        term_anchor = {}
        if btype == "Q":
            polarity = blk.get("params", {}).get("polarity", "npn")
            node_type = "pnp" if polarity == "pnp" else "npn"
            term_anchor = {"B": "B", "C": "C", "E": "E"}
            # 符号中心跟 C/E 端子走（列距拉宽后块矩形只是包络）
            ce = [terminals.get("C"), terminals.get("E")]
            ce = [t for t in ce if t]
            if ce:
                bc = ((sum(t[0] for t in ce) / len(ce)),
                      (sum(t[1] for t in ce) / len(ce)))
        elif btype == "M":
            polarity = blk.get("params", {}).get("polarity", "nmos")
            node_type = "pmos" if polarity == "pmos" else "nmos"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
            ds = [terminals.get("D"), terminals.get("S")]
            ds = [t for t in ds if t]
            if ds:
                bc = ((sum(t[0] for t in ds) / len(ds)),
                      (sum(t[1] for t in ds) / len(ds)))
        elif btype == "J":
            node_type = "njfet"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
        elif btype in ("U", "OPAMP"):
            node_type = "op amp"
            term_anchor = {"in1": "-", "in2": "+", "out": "out"}

        if node_type:
            lines.append("  \\node[%s] (%s) at %s {};"
                         % (node_type, bname, PT(bc)))
            for tname, tpos in terminals.items():
                anchor = term_anchor.get(tname, tname)
                lines.append("  \\draw %s -- (%s.%s);"
                             % (PT(tpos), bname, anchor))
            continue

        gate_type = _GATE_MAP.get(btype)
        if gate_type:
            lines.append("  \\node[%s] (%s) at %s {};"
                         % (gate_type, bname, PT(bc)))
        elif btype == "IC":
            params = blk.get("params", {})
            label = params.get("label", bname)
            npins = max(len(terminals), 4)
            lines.append("  \\node[dipchip, num pins=%d, hide numbers] (%s) "
                         "at %s {%s};" % (npins, bname, PT(bc), label))
        elif btype in ("Block", "SUM"):
            lines.append("  \\node[rectangle, draw, minimum width=1cm, "
                         "minimum height=0.7cm] (%s) at %s {%s};"
                         % (bname, PT(bc), bname))
        else:
            lines.append("  \\node[rectangle, draw, minimum width=1cm] "
                         "(%s) at %s {%s};" % (bname, PT(bc), bname))
        for tname, tpos in terminals.items():
            anchor = _BLOCK_ANCHOR.get(tname, tname)
            lines.append("  \\draw %s -- (%s.%s);"
                         % (PT(tpos), bname, anchor))

    # ---- 地符号（挂线已入 runs；单次翻转）----
    if ground_hook and ground:
        _xt, _yt, x_s, y_s = ground_hook
        lines.append("  \\draw %s node[ground]{};" % PT((x_s, y_s)))

    # ---- 结点圆点（≥3 支：run 端点 + 元件引脚 + 块端子）----
    end_count = {}
    for pts, _net, _owner in all_runs:
        if len(pts) < 2:
            continue
        for p in (pts[0], pts[-1]):
            k = (round(p[0], 3), round(p[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    for dev in devices:
        for pin in dev["pins"]:
            k = (round(pin[0], 3), round(pin[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    for blk in blocks:
        for tpos in blk.get("terminals", {}).values():
            k = (round(tpos[0], 3), round(tpos[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    for k, count in sorted(end_count.items()):
        if count >= 3:
            lines.append("  \\filldraw %s circle[radius=1.6pt];"
                         % PT((k[0], k[1])))

    # ---- 开路端子 / 端口 ----
    for op in opens:
        lines.append("  \\draw %s node[ocirc]{};" % PT(op["pos"]))
    for port in ports:
        x, row = port["pos"]
        pname = port.get("name", "")
        lines.append("  \\draw %s node[ocirc]{};" % PT((x, row)))
        if pname and pname[0].isalpha():
            lab = _tex_escape(pname)
            lp = to_tikz(x - 0.45, row)
            lines.append("  \\node[anchor=east] at (%.4f, %.4f) {%s};"
                         % (lp[0], lp[1], lab))

    lines.append("\\end{circuitikz}}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n"


def emit_from_geom_json(geom_path, spec=None):
    """从 geom.json 文件生成 TikZ。"""
    with open(geom_path, "r", encoding="utf-8") as f:
        geom = json.load(f)
    return emit_tikz(geom, spec)
