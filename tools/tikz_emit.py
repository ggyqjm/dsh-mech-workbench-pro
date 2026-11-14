#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B20 tikz_emit：geom → circuitikz .tex。只翻译，不做任何布局/美术决策。

B20 标注层统一：标签决策全部来自 scripts/schematic_labels.place_labels()
（唯一决策层），本模块把计划逐条发射为
  \\node[anchor=center] at (<x>,<y>) {<TeX>};   % B20L owner=.. kind=.. anchor=..
坐标换算唯一出口 = schematic_labels.engine_to_tikz_frame（emit 与 parity
解析共用）。旧自带的候选面评分/三端专用分支/l=/a= 语义/端口独立评分/
两遍实测回灌已全部删除——B19-4 的病史（tikz 自带一套标签语义）到此为止。

渲染语义（B21-3 改）：
  - wires/rails/ground hook：drawing 真相源（轨复用共享 rail_runs）
  - 结点圆点：共享 junction_dots（同一口径）
  - 块：Q/M/J/U → circuitikz 三端形状（极性取 kind）；门 → 矩形+运算符
    （任务书禁 IEEE 形状，取反类输出小圆）；TRI/DFF/COUNTER/MUX → 矩形
    + 内部符号；Sum → 圆 + Σ + 按(sign) 的 ±；Block → 矩形 + 增益名内写；
    IC → dipchip + 脚名（tiny）
  - 端口：ocirc 标记（名字属于计划）
  - 标签：正交两端件改 l=（位号）/a=（数值）交给 TeX 排版（任务书 §附）；
    斜置件与三端/块/端口仍由计划外置 \node（circuitikz 无对应机制）

faults（仅测试注入）：透传给 place_labels（nodes/rot45/face:*）。
"""
import json
import math
import re

import schematic_labels as labels_layer

EPS = 1e-6

# ---------------------------------------------------------------------------
# 元件类型 → circuitikz 映射表（渲染语义）
# ---------------------------------------------------------------------------
_TO_MAP = {
    "R": "R", "R_pot": "vR", "R_var": "vR",
    "C": "C", "C_pol": "cC", "C_var": "vC",
    "L": "cute inductor", "L_core": "cute inductor",
    "D": "D", "D_zener": "zD", "D_schottky": "sD", "D_led": "leD",
    "V": "V", "VAC": "sV",
    # v1.7.5：独立电流源必须是**圆圈+箭头**（国标/IEC；用户硬要求）。
    # circuitikz 的 to[I] / to[isource] 在 european 下画成"圆圈+横杠"，与直流
    # 电压源 to[V]（圆圈+竖线）几乎同形，学生分不清 → 改 to[dcisource]（圆圈+箭头）。
    # 对照实测见 tools/srcprobe.png：to[I]=横杠 / to[isource]=横杠 / to[dcisource]=箭头。
    "I": "dcisource",
    "G": "cisource",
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

# B21-3：门 → 矩形 + 内部运算符（任务书 §2.3：IEEE 形状一律不用）；
# 取反类（NAND/NOR/XNOR/NOT）在 out 端子上画输出小圆。
_GATE_OP_TEX = {
    "AND": "\\&", "NAND": "\\&",
    "OR": "$\\geq 1$", "NOR": "$\\geq 1$",
    "XOR": "$=1$", "XNOR": "$=1$",
    "NOT": "$1$", "BUFFER": "$1$",
}
_GATE_BUBBLE = {"NAND", "NOR", "XNOR", "NOT"}


def _rect_anchor(tpos, rect):
    """端子 → 矩形节点的地理锚点（端子恒在块边上，引线沿边正交，H5）。"""
    x0, y0, x1, y1 = rect
    px, py = tpos
    if abs(px - x0) <= EPS:
        return "west"
    if abs(px - x1) <= EPS:
        return "east"
    if abs(py - y0) <= EPS:
        return "south"
    return "north"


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


def _tex_escape(s):
    """块名进 TeX 前的保守转义：只留字母数字（块名本就是 [A-Za-z]\\w 级）。"""
    return re.sub(r"[^A-Za-z0-9]", "", str(s))


def _la_label_boxes(devices, plan):
    """估 circuitikz l=/a= 会把标签落在哪（engine 坐标盒）。

    l= 侧 = 路径方向逆时针 90°（实测：右行在上、左行在下、下行在右、
    上行在左——G22 的 C1/C2/VAC 与 circuitikz 一致），默认偏离本体
    0.42 格；a= 在对侧。只估已进计划的 des/val。
    """
    boxes = {}
    for dev in devices:
        pins = dev.get("pins") or []
        if len(pins) < 2:
            continue
        p1, p2 = pins[0], pins[1]
        if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
            continue            # 斜置件不走 l=/a=，不参与
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        ln = math.hypot(dx, dy) or 1.0
        lx, ly = dy / ln, -dx / ln
        bc = dev.get("body_center") or ((p1[0] + p2[0]) / 2.0,
                                        (p1[1] + p2[1]) / 2.0)
        for lb in plan:
            if lb["owner"] != dev["name"] or lb["kind"] not in ("des", "val"):
                continue
            b = lb["box"]
            w, h = b[2] - b[0], b[3] - b[1]
            sg = 1.0 if lb["kind"] == "des" else -1.0
            cx, cy = bc[0] + sg * lx * 0.42, bc[1] + sg * ly * 0.42
            boxes[(dev["name"], lb["kind"])] = [cx - w / 2.0, cy - h / 2.0,
                                                cx + w / 2.0, cy + h / 2.0]
    return boxes


def _la_collisions(devices, plan):
    """l=/a= 会互相压字的器件名集合（G22 的 C₂ 与 R_L 的 100Ω 就是 1 格
    叠放的两只水平件，l/a 各自向内 → 撞在间隙里）。只有这些件退回计划
    \\node；其余照旧交给 TeX，避免把本来干净的 l/a 版式改坏。"""
    boxes = _la_label_boxes(devices, plan)
    keys = list(boxes)
    out = set()
    # pad 放宽到 0.6 格：计划盒宽对全大写标签（VCC）低估约 0.2 格，且
    # circuitikz 的 l/a 间距比 0.42 略大，需要余量才能兜住 G15 的
    # V_CC 与 "-6V" 这类"看着分开、实际贴上"的相邻件。
    pad = 0.70
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            n1, n2 = keys[i][0], keys[j][0]
            if n1 == n2:
                continue
            a, b = boxes[keys[i]], boxes[keys[j]]
            if (a[2] + pad < b[0] or b[2] + pad < a[0]
                    or a[3] + pad < b[1] or b[3] + pad < a[1]):
                continue
            out.add(n1)
            out.add(n2)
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

    # ---- 2 端元件（v1.7.1 A-fix：l=/a= 全量停用，标签统一走计划
    # \node——见下方器件循环注释；B21-5 的 la_collisions 机制随之退役）----
    labeled_via_to = set()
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
        orthogonal = (abs(p1[0] - p2[0]) <= EPS
                      or abs(p1[1] - p2[1]) <= EPS)
        # v1.7.1 A-fix（退回单③）：l=/a= 全量停用。circuitikz 的 l/a 默认
        # 锚点只认"垂直件右/水平件上"这类固定方位，引擎计划的面/盒在渲染
        # 里被完全无视——G18 的 RL 计划在 above-right 净面，TeX 却按默认
        # 位摆到中腰右侧的母线上（G19 的 R1a/R1b/R3b/RL/10kΩ 同病）。标签
        # 全量改走计划 \node（B21-5 已有通路），计划盒=渲染盒，构造侧
        # lint 才对渲染结果有约束力。B21-3 的"交给 TeX 排版"初衷由
        # place_labels 的面序/让位机制承担。
        _ = orthogonal
        lines.append("  \\draw %s to[%s] %s;" % (PT(p1), to_type, PT(p2)))
        # v1.7.5：受控电流源要"菱形+箭头"。circuitikz european 的 cisource 只画
        # 菱形+一道横杠（无箭头，见 tools/srcprobe3.png），所以在其上叠一根轴向
        # 箭头：方向 = p1 → p2（与 I 源 nodes[0]→nodes[1] 同约定）。
        if to_type == "cisource":
            cx = (p1[0] + p2[0]) / 2.0
            cy = (p1[1] + p2[1]) / 2.0
            half = 0.11                      # 箭头半长（数据单位=格）
            vert = abs(p1[0] - p2[0]) <= EPS
            if vert:
                a0 = (cx, cy - half)
                a1 = (cx, cy + half)
            else:
                a0 = (cx - half, cy)
                a1 = (cx + half, cy)
            if (a1[0] - a0[0]) * (p2[0] - p1[0]) + (a1[1] - a0[1]) * (p2[1] - p1[1]) < 0:
                a0, a1 = a1, a0              # 保证箭头指向 p2
            lines.append("  \\draw[->,>=stealth] %s -- %s;" % (PT(a0), PT(a1)))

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
        kind_name = blk.get("kind") or ""
        if btype == "Q":
            # B21-3：极性取 kind（QP 的 kind=Q_pnp，params 是空的——旧读法漏掉）
            polarity = (blk.get("params", {}).get("polarity")
                        or kind_name.partition("_")[2] or "npn")
            node_type = "pnp" if polarity == "pnp" else "npn"
            term_anchor = {"B": "B", "C": "C", "E": "E"}
            ce = [terminals.get("C"), terminals.get("E")]
            ce = [t for t in ce if t]
            if ce:
                bc = ((sum(t[0] for t in ce) / len(ce)),
                      (sum(t[1] for t in ce) / len(ce)))
        elif btype == "M":
            polarity = (blk.get("params", {}).get("polarity")
                        or kind_name.partition("_")[2] or "nmos")
            node_type = "pmos" if polarity == "pmos" else "nmos"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
            # B21-5 修补：栅极侧用 C/E 端子（grid 对 M 也建 B/C/E），
            # 使符号中心落在 C/E 列 → C/E 引线竖直、B 引线水平，消灭斜线。
            ce = [terminals.get("C"), terminals.get("E")]
            ce = [t for t in ce if t]
            if ce:
                bc = ((sum(t[0] for t in ce) / len(ce)),
                      (sum(t[1] for t in ce) / len(ce)))
        elif btype == "J":
            polarity = (blk.get("params", {}).get("polarity")
                        or kind_name.partition("_")[2] or "njfet")
            node_type = "pjfet" if polarity == "pjfet" else "njfet"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
            ce = [terminals.get("C"), terminals.get("E")]
            ce = [t for t in ce if t]
            if ce:
                bc = ((sum(t[0] for t in ce) / len(ce)),
                      (sum(t[1] for t in ce) / len(ce)))
        elif btype in ("U", "OPAMP"):
            node_type = "op amp"
            term_anchor = {"in1": "-", "in2": "+", "out": "out"}

        if node_type:
            # v1.7.2 T2：高侧管翻转（grid place_blocks 的 e_up）必须落实到
            # 符号——mpl 通道用 orient="my" 翻转字形，tikz 通道此前漏掉：
            # 翻转布局里 E 端子在上、C 在下，而 npn/pnp 形状的锚点固定
            # C 上/E 下，锚点式引线会横穿符号（G13 渲染可见：一条纵贯线
            # 把 C/E/地连成一体）。yscale=-1 把锚点一起镜像，引线恢复正交。
            flip = bool(blk.get("flip"))
            lines.append("  \\node[%s%s] (%s) at %s {};"
                         % (node_type, ", yscale=-1" if flip else "",
                            bname, PT(bc)))
            # B21-5 修补：消灭锚点式导线（\draw (x,y) -- (M1.B)），
            # 全发数字坐标。circuitikz 晶体管/运放的脚锚点实测在节点中心
            # （offset≈0），故引线终点 = 符号中心 bc。
            # 对会形成斜线的端子（如运放 in1/in2 不在中心行），走 L 形正交
            # 路由：先沿端子行/列走到 bc 的行/列，再入中心。
            # v1.7.2 T2 修正（引线越界）：\\node[npn/pmos/…] 的节点中心落在
            # C/E（D/S）锚点列上、形状向基极侧延伸，但 C/E 锚点并不在中心——
            # 各端子引线一律改锚点式（\draw (tpos) -- (name.anchor)），墨迹
            # 止于真实锚点。B21-5 的"全到中心"发射使 B 引线横穿符号内部、
            # C/E 引线在中心相碰（G1 渲染可见：晶体管被引线自身短路成一条
            # 墨迹，v1.7.1 的预言机对它失明）。锚点的 x 与端子列同列、B/G
            # 锚点与端子同行——引线保持水平/竖直正交，无斜线回归。
            for tname, tpos in terminals.items():
                # grid 对 Q/M/J 统一用 B/C/E 端子名；形状锚点名 npn 是
                # B/C/E，MOS/JFET 是 G/D/S——先归一到形状锚点名。
                shape_tname = tname
                if btype in ("M", "J"):
                    shape_tname = {"B": "G", "C": "D", "E": "S"}.get(tname, tname)
                anchor = term_anchor.get(shape_tname)
                if anchor and node_type != "op amp" and not (
                        shape_tname in ("D", "S") and btype in ("M", "J")):
                    lines.append("  \\draw %s -- (%s.%s);"
                                 % (PT(tpos), bname, anchor))
                    continue
                if shape_tname in ("D", "S") and btype in ("M", "J"):
                    # v1.7.2 T2：MOS/JFET 的 D/S 锚点实测落在节点中心
                    # （npn 的 C/E 锚点在沟道端，MOS/JFET 的在中心），
                    # 锚点式引线会在中心相碰短接 D/S 两网（G2 渲染可见）。
                    # 改发数值停点：竖直引线止于沟道端 = 中心 ±0.5573cm
                    # （与 npn C/E 同一形状尺寸；scalebox 等比缩放，
                    # flip（yscale=-1）对锚点对称，停点不变）。
                    dy_tikz = -0.5573 if shape_tname == "D" else 0.5573
                    stop = (bc[0], -bc[1] + dy_tikz)
                    lines.append("  \\draw %s -- (%.4f, %.4f);"
                                 % (PT(tpos), stop[0], stop[1]))
                    continue
                dx = tpos[0] - bc[0]
                dy = tpos[1] - bc[1]
                if abs(dx) < 1e-6 or abs(dy) < 1e-6:
                    # 已正交：直连
                    lines.append("  \\draw %s -- %s;" % (PT(tpos), PT(bc)))
                else:
                    # L 形：先水平后竖直（优先沿端子行走到中心列）
                    mid = (bc[0], tpos[1])
                    lines.append("  \\draw %s -- %s -- %s;"
                                 % (PT(tpos), PT(mid), PT(bc)))
            continue

        # ---- B21-3：门/时序/运算块——任务书 §2.3 形状（禁 IEEE 形状）。
        # 端子恒落在块矩形边上 → 引线沿边正交（H5），锚点按地理方位推。----
        def _emit_rect_leads():
            for tname, tpos in terminals.items():
                anchor = _rect_anchor(tpos, rect)
                if (abs(tpos[0] - rect[0]) <= EPS
                        or abs(tpos[0] - rect[2]) <= EPS
                        or abs(tpos[1] - rect[1]) <= EPS
                        or abs(tpos[1] - rect[3]) <= EPS):
                    # B21-4：端子已贴块边——导线/开路标记直接触及本体墨迹，
                    # 真引线 (tpos)--(anchor) 会沿块边把同侧端子并成同一
                    # 墨迹分量（多个端子共享 west/east 锚点 → 端点合并 →
                    # L1/L4/L5 假短接）。改发 \path（无墨迹）：锚点关系仍
                    # 登记在 tex 里，符号测试的锚点断言口径不变。
                    lines.append("  \\path %s -- (%s.%s);"
                                 % (PT(tpos), bname, anchor))
                    continue
                lines.append("  \\draw %s -- (%s.%s);"
                             % (PT(tpos), bname, anchor))

        gate_op = _GATE_OP_TEX.get(btype)
        if gate_op:
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), gate_op))
            if btype in _GATE_BUBBLE and terminals.get("out"):
                # 输出小圆画在 out 端子上（贴块边，导线终点即圆心）
                lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                             "minimum size=4pt]{};" % PT(terminals["out"]))
            _emit_rect_leads()
            continue
        if btype in ("TRI", "DFF", "COUNTER", "MUX"):
            inner = {"TRI": "$\\nabla$", "DFF": "D",
                     "COUNTER": "CTR", "MUX": "MUX"}[btype]
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), inner))
            if btype == "DFF" and terminals.get("clk"):
                ck = terminals["clk"]
                lines.append("  \\node at %s {$>$};"
                             % PT((ck[0] + 0.28, ck[1])))
            _emit_rect_leads()
            continue
        if btype == "SUM":
            r = 0.6
            bcx, bcy = bc
            lines.append("  \\node[circle, draw, minimum size=%.2fcm] (%s) "
                         "at %s {$\\Sigma$};" % (2 * r, bname, PT(bc)))
            sign = (blk.get("params", {}).get("sign") or "")
            for idx, tname in enumerate(sorted(
                    k for k in terminals if k.startswith("in"))):
                ch = sign[idx] if idx < len(sign) else ""
                if not ch:
                    continue
                tpos = terminals[tname]
                dx, dy = tpos[0] - bcx, tpos[1] - bcy
                dl = math.hypot(dx, dy) or 1.0
                lines.append("  \\node at %s {%s};"
                             % (PT((bcx + dx / dl * (r - 0.15),
                                    bcy + dy / dl * (r - 0.15))),
                                "$+$" if ch == "+" else "$-$"))
            for tname, tpos in terminals.items():
                on_left = abs(tpos[0] - rect[0]) <= EPS
                on_right = abs(tpos[0] - rect[2]) <= EPS
                if (on_left or on_right) \
                        and abs(tpos[1] - bcy) <= r + EPS:
                    # 圆边水平可达：直接水平接到圆上该高度的点（H5）
                    # 目标点必须过 to_tikz 换算（引擎/tikz 系不能混用）
                    tt = to_tikz(bcx - r if on_left else bcx + r, tpos[1])
                    lines.append("  \\draw %s -- (%.4f, %.4f);"
                                 % (PT(tpos), tt[0], tt[1]))
                elif on_left or on_right:
                    # 端子偏离圆心高度：沿块边竖直走到 bcy 再水平进圆
                    side = "west" if on_left else "east"
                    lines.append("  \\draw %s -- %s -- (%s.%s);"
                                 % (PT(tpos), PT((tpos[0], bcy)),
                                    bname, side))
                else:
                    lines.append("  \\draw %s -- (%s.%s);"
                                 % (PT(tpos), bname,
                                    _rect_anchor(tpos, rect)))
            continue
        if btype == "IC":
            # B21-5：弃用 dipchip。dipchip 的 pin 锚点按编号固定在左右两侧，
            # 而 embed() 按网表拓扑把端子排在块边——锚点在左、端子在右的就被
            # 拉成斜线穿本体（G25 555 的 trg/out 正是此病）。改自绘矩形：
            # 端子已在块边上，导线直接触边，无需引线（零斜线的根本保证）。
            model = blk.get("params", {}).get("type") or btype
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm, inner sep=0pt] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), _tex_escape(str(model))))
            bcx, bcy = bc
            rx0, ry0, rx1, ry1 = rect
            for tname, tpos in terminals.items():
                # 脚名放在块内贴边处：沿中心→端子方向向内推 0.22cm，并按
                # 端子所在边对齐锚点，保证文字完全落在块内、不压边框。
                dx, dy = tpos[0] - bcx, tpos[1] - bcy
                dl = math.hypot(dx, dy) or 1.0
                off = 0.22
                lx = tpos[0] - dx / dl * off
                ly = tpos[1] - dy / dl * off
                # 按端子落在矩形哪条边定锚点（与 _rect_anchor 同口径）：
                # 文字从锚点向块内延伸，保证不出框。
                if abs(tpos[0] - rx0) <= EPS:
                    anchor = "west"        # 左边：文字向右（内）
                elif abs(tpos[0] - rx1) <= EPS:
                    anchor = "east"        # 右边：文字向左（内）
                elif abs(tpos[1] - ry0) <= EPS:
                    anchor = "north"       # 下边(y0→tex 顶)：文字向下（内）
                else:
                    anchor = "south"       # 上边(y1→tex 底)：文字向上（内）
                lines.append("  \\node[font=\\tiny, anchor=%s] at %s {%s};"
                             % (anchor, PT((lx, ly)), tname.upper()))
            continue
        # Block 与其余：矩形 + 增益名写在块内（任务书 §2.3）
        lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                     "minimum height=%.2fcm] (%s) at %s {%s};"
                     % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                        bname, PT(bc), _tex_escape(blk["name"])))
        _emit_rect_leads()
        continue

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

    # ---- 标签（共享计划逐条发射；正交两端件的 des/val 已由 to[] 的
    # l=/a= 承载，不重复；行尾自描述元数据供 parity 门解析）----
    # v1.7.3 T1（Route B）：稠密图标签 8pt——字号由 spec.label_pt 决定，
    # 与 place_labels 的 _DENSE_* 估计同源（estimate = render）。
    try:
        _label_pt = float((spec or {}).get("label_pt") or 10.0)
    except (TypeError, ValueError):
        _label_pt = 10.0
    _font = "" if abs(_label_pt - 10.0) < 1e-6 else \
        ",font=\\fontsize{%g}{%g}\\selectfont" % (_label_pt, _label_pt * 1.2)
    for lb in plan:
        if lb["kind"] in ("des", "val") and lb["owner"] in labeled_via_to:
            continue
        t = to_tikz(lb["pos"][0], lb["pos"][1])
        rot = ", rotate=%.1f" % lb["rotate"] if lb.get("rotate") else ""
        meta = "%% B20L owner=%s kind=%s anchor=%s" % (lb["owner"],
                                                       lb["kind"],
                                                       lb["anchor"])
        lines.append("  \\node[anchor=center%s%s] at (%.4f, %.4f) {%s};  %s"
                     % (rot, _font, t[0], t[1], lb["text"], meta))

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
