#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B20 tikz_emit：geom → circuitikz .tex。只翻译，不做任何布局/美术决策。

B20 标注层统一：标签决策全部来自 scripts/schematic_labels.place_labels()
（唯一决策层），本模块把计划逐条发射为
  \\node[anchor=center] at (<x>,<y>) {<TeX>};   % B20L owner=.. kind=.. anchor=..
坐标换算唯一出口 = schematic_labels.engine_to_tikz_frame（emit 与 parity
解析共用）。旧自带的候选面评分/三端专用分支/l=/a= 语义/端口独立评分/
两遍实测回灌已全部删除——B19-4 的病史（tikz 自带一套标签语义）到此为止。

渲染语义保留：
  - wires/rails/ground hook：drawing 真相源（轨复用共享 rail_runs）
  - 结点圆点：共享 junction_dots（同一口径）
  - 块：Q/M/J/U → circuitikz 三端形状；门 → ieeestd（TRI 无 circuitikz
    形状，回退矩形块）；Block/Sum/IC → 空盒（名字由计划外置发射）
  - 端口：ocirc 标记（名字属于计划）

faults（仅测试注入）：透传给 place_labels（nodes/rot45/face:*）。
"""
import json
import re

import schematic_labels as labels_layer

# ---------------------------------------------------------------------------
# 元件类型 → circuitikz 映射表（渲染语义）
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
# TRI（三态门）：circuitikz ieeestd 无 tri 形状（B20 探针实测），回退
# 矩形块 + 地理锚点（in→west / out→east / en→south）。
_TRI_ANCHOR = {"in": "west", "out": "east", "en": "south"}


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


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------
def emit_tikz(drawing, spec=None, faults=None):
    """从 embed() 的 drawing dict 生成 TikZ 源码（标签全部来自共享计划）。"""
    spec = spec or {}
    devices = drawing.get("devices", [])
    blocks = drawing.get("blocks", [])
    wires = _dedupe_wires(drawing.get("wires", []))
    opens = drawing.get("opens", [])
    ports = drawing.get("ports", [])
    ground = drawing.get("ground")

    rail_runs, ground_hook = labels_layer.rail_runs(drawing)
    all_runs = list(wires) + list(rail_runs)
    if ground_hook:
        x_t, y_t, x_s, y_s = ground_hook
        all_runs.append(([(x_t, y_t), (x_s, y_s)], ground, "gnd"))

    plan = labels_layer.place_labels(drawing, spec, faults=faults)
    x0, y0 = labels_layer.engine_to_tikz_frame(drawing)

    def to_tikz(x, y):
        """唯一出口：engine(向下行号) → tikz(y 向上)。"""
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

    # ---- 走线 + 轨（P0-1 口径：全量）----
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

    # ---- 2 端元件（裸 to[]——标签由共享计划统一外置发射）----
    for dev in devices:
        kind = dev["kind"]
        name = dev["name"]
        pins = dev["pins"]
        etype = dev["type"]
        if len(pins) < 2:
            continue
        p1, p2 = pins[0], pins[1]
        to_type = _TO_MAP.get(etype)
        if not to_type:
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
            continue
        lines.append("  \\draw %s to[%s] %s;" % (PT(p1), to_type, PT(p2)))

    # ---- 块（Q/U/门/IC/Block/Sum——只画形状，名字由计划发射）----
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
            for tname, tpos in terminals.items():
                anchor = _BLOCK_ANCHOR.get(tname, tname)
                lines.append("  \\draw %s -- (%s.%s);"
                             % (PT(tpos), bname, anchor))
            continue
        if btype == "TRI":
            # ieeestd 无 tri 形状（探针实测）——矩形块 + 地理锚点
            lines.append("  \\node[rectangle, draw] (%s) at %s {};"
                         % (bname, PT(bc)))
            for tname, tpos in terminals.items():
                anchor = _TRI_ANCHOR.get(tname, "center")
                lines.append("  \\draw %s -- (%s.%s);"
                             % (PT(tpos), bname, anchor))
            continue
        if btype == "IC":
            params = blk.get("params", {})
            npins = max(len(terminals), 4)
            lines.append("  \\node[dipchip, num pins=%d, hide numbers] (%s) "
                         "at %s {};" % (npins, bname, PT(bc)))
        else:
            # Block/Sum/其余：空矩形（名字标签由计划外置）
            lines.append("  \\node[rectangle, draw, minimum width=1cm, "
                         "minimum height=0.7cm] (%s) at %s {};"
                         % (bname, PT(bc)))
        for tname, tpos in terminals.items():
            anchor = _BLOCK_ANCHOR.get(tname, tname)
            lines.append("  \\draw %s -- (%s.%s);"
                         % (PT(tpos), bname, anchor))

    # ---- 地符号（挂线已入 runs；单次翻转）----
    if ground_hook and ground:
        _xt, _yt, x_s, y_s = ground_hook
        lines.append("  \\draw %s node[ground]{};" % PT((x_s, y_s)))

    # ---- 结点圆点（≥3 支：共享 junction_dots 同一口径）----
    for k in labels_layer.junction_dots(drawing):
        lines.append("  \\filldraw %s circle[radius=1.6pt];" % PT(k))

    # ---- 开路端子 / 端口（标记；名字标签属于计划）----
    for op in opens:
        lines.append("  \\draw %s node[ocirc]{};" % PT(op["pos"]))
    for port in ports:
        lines.append("  \\draw %s node[ocirc]{};" % PT(port["pos"]))

    # ---- 标签（共享计划逐条发射；行尾自描述元数据供 parity 门解析）----
    for lb in plan:
        t = to_tikz(lb["pos"][0], lb["pos"][1])
        rot = ", rotate=%.1f" % lb["rotate"] if lb.get("rotate") else ""
        meta = "%% B20L owner=%s kind=%s anchor=%s" % (lb["owner"],
                                                       lb["kind"],
                                                       lb["anchor"])
        lines.append("  \\node[anchor=center%s] at (%.4f, %.4f) {%s};  %s"
                     % (rot, t[0], t[1], lb["text"], meta))

    lines.append("\\end{circuitikz}}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# parity 解析：从发射产物读回标签（owner/kind/anchor/位置）——门不信任
# 计划回读，直接对账 .tex。
# ---------------------------------------------------------------------------
_B20L = re.compile(
    r"\\node\[anchor=center(?:, rotate=([\d.]+))?\] at \(([-\d.]+), ([-\d.]+)\) "
    r"\{(.*)\};\s*% B20L owner=(\S+) kind=(\S+) anchor=(\S+)")


def parse_labels(tex, drawing):
    """tex → [{"owner","kind","anchor","rotate","pos"(引擎坐标),"text"}]。"""
    x0, y0 = labels_layer.engine_to_tikz_frame(drawing)
    out = []
    for m in _B20L.finditer(tex):
        rot, tx, ty, text, owner, kind, anchor = m.groups()
        out.append({
            "owner": owner, "kind": kind, "anchor": anchor,
            "rotate": float(rot) if rot else 0.0,
            "pos": (float(tx) + x0, y0 - float(ty)),
            "text": text,
        })
    return out


def emit_from_geom_json(geom_path, spec=None):
    """从 geom.json 文件生成 TikZ。"""
    with open(geom_path, "r", encoding="utf-8") as f:
        geom = json.load(f)
    return emit_tikz(geom, spec)
