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
import schematic_grid as _dgrid     # v1.9.0：GATE_BUBBLE_TYPES/BUBBLE_D 单源
import schematic_symbols as _syms   # v1.7.6：pin_defs 的 flags（clk/invert）

EPS = 1e-6

# 仅 test 变异用：强制 IEC 皮肤按 ANSI 墨迹发射（MUT-G8"错皮肤必红"），
# 产品路径恒为 False。
FORCE_ANSI_INK = False

# v1.11.0 S2b（任务书 §8.2-1）：整图统一线宽。门体、引线、导线、结点都取
# 这一个值——旧实现门体 1.0pt、导线 0.4pt（默认），渲染像两套图拼在一起。
GATE_STROKE_PT = 0.9
# 变异钩子：门体单独线宽（None = 跟 GATE_STROKE_PT 一致）。仅测试改它。
GATE_BODY_STROKE_PT = None

# ---------------------------------------------------------------------------
# kind → circuitikz 映射表（渲染语义）。v1.7.6 起按 **kind**（注册表键）查表，
# 不再按大写化的 type 查——此前 _etype() 把 "R_pot" 变 "R_POT" 而表键是混合
# 大小写，导致精化两端件在 tikz 通道整表查空、整张图退 mpl（探针实测）。
# 旧 _GATE_MAP/_BLOCK_NODE_MAP（ieeestd 死表）删除：门/块实际走 §blocks 循环
# 的 btype 分发（B21-3 已矩形化），死表是"上一轮报了没改"错觉的根源。
# ---------------------------------------------------------------------------
_TO_MAP = {
    "R": "R", "R_pot": "vR",
    "C": "C", "C_pol": "cC",
    # v1.7.6 V1：european 的 to[inductor] 是实心黑块、to[cute inductor] 是
    # 一小团——都不合教材（3-4 个半圆弧占满 1 格）。探针实测
    # to[american inductor] 恰为 3 个大半圆弧，采用（宏名 american 仅是
    # circuitikz 的形状族名，画的正是国标弧线圈）。
    "L": "american inductor", "L_core": "american inductor",
    "L_var": "american inductor",
    "D": "D", "D_zener": "zD", "D_schottky": "sD", "D_led": "leD",
    # v1.7.6 §3.5：变容/光电二极管用 circuitikz 现成宏（探针 tex_p2 实测）
    "D_var": "varcap", "D_photo": "photodiode",
    # V 宏照发，叠画白底圆+垂直杠修正（见器件循环）
    "V": "V", "VAC": "sV",
    # v1.7.5：独立电流源=圆圈+箭头（dcisource；探针 tools/srcprobe.png）
    "I": "dcisource",
    "G": "cisource",
    "SW": "switch", "SW_push": "switch",
    "FUSE": "fuse", "LAMP": "lamp",
    "BRIDGE": "bridge",
}
# v1.7.6 §3.5：自绘两端件（circuitikz 老库无对应宏；几何进规范表形状定义）
# v1.7.7：需要在符号外补一圈「国标外圆」的器件（GB/T 4728.5）。
# 网表里晶体管常写作裸 kind="Q"/"M"（极性由 spec 另给），校样格里写作
# Q_npn/M_nmos，两种写法都要覆盖，故用白名单而不是前缀。
_TRANSISTOR_KINDS = frozenset((
    "Q", "Q_npn", "Q_pnp", "Q_photo",
    "M", "M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d",
    "J", "J_njfet", "J_pjfet", "IGBT",
))
_TWO_TERM_CUSTOM = ("D_tvs", "DIAC", "XTAL", "RES_LC", "JUMP",
                    "SAW", "VREF", "FILTER", "TG")
# v1.8.6：4/5 脚固定引脚块符号只有 mpl 字形通道；circuitikz 通道如实拒答，
# 由 render_cell/auto 路由退 mpl（不许画成通用方块冒充）。
_GLYPH_BLOCK_KINDS = frozenset(("OPTO", "OTA", "HALL", "RELAY", "STEPPER"))
_NODE_MAP = {
    "Q_npn": "npn", "Q_pnp": "pnp",
    "M_nmos": "nmos", "M_pmos": "pmos",
    "J_njfet": "njfet", "J_pjfet": "pjfet",
    "U": "op amp",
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
# v1.7.6 §3.5：数字块内部标记（矩形制，GB/T 4728.12 / 阎石记法）
_BLOCK_MARK_TEX = {
    "DLATCH": "DL", "TFF": "T", "RS": "RS", "DEC": "DEC", "ENC": "ENC",
    "HA": "HA", "FA": "FA", "SRG": "SRG", "RAM": "RAM", "JKFF": "JK",
    "MEM": "RAM",
}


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
def _gate_bubble_center(rect, cy):
    """门级图反相泡圆心（v1.9.0 D1）：输出侧体边外切（d=0.12 格，
    占引线前段）。独立小函数——测试变异（MUT-E2 泡位）从这注入。"""
    return (rect[2] + _dgrid.GATE_BUBBLE_D / 2.0, cy)


def _seq_bubble_positions(blk, spec, terminals):
    """时序块极性泡圆心（v1.9.0 D2，任务书 §7.6 E6/E7）：

    * spec.clock == "negedge" → 时钟脚体边外侧反相泡（d=0.12 格，与
      时钟三角外接——三角在体内，泡在体外，共-pin 相切）；
    * spec.active_low = [脚名...] → 声明脚体边外侧反相泡（低有效）；
      未声明脚一律无泡（同步端 enable/load 不许有）。
    泡心 = 端子沿"块中心→端子"外法向外推 d/2（体边外切）。
    独立小函数——测试变异（MUT-E6b / MUT-E7）从这注入。
    """
    out = []
    d = 0.12
    rect = blk["rect"]
    bcx = (rect[0] + rect[2]) / 2.0
    bcy = (rect[1] + rect[3]) / 2.0

    def outward(tpos):
        dx, dy = tpos[0] - bcx, tpos[1] - bcy
        dl = math.hypot(dx, dy) or 1.0
        return (tpos[0] + dx / dl * d / 2.0, tpos[1] + dy / dl * d / 2.0)

    clock = str((spec or {}).get("clock") or "").lower()
    if clock == "negedge" and "clk" in terminals:
        out.append(("clk", outward(terminals["clk"])))
    for tname in (spec or {}).get("active_low") or []:
        if tname in terminals:
            out.append((str(tname), outward(terminals[tname])))
    return out


_MUT_MIRROR_FLIP = False    # 仅测试用：翻转发射端 mirror（不动锚点表）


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
    # S5.3f：先验正交（注入的斜段必须在合并前被抓住），再按 (net,行/列) 合并
    _assert_wire_runs_orthogonal(all_runs)
    all_runs = labels_layer.merge_runs(all_runs)

    plan = labels_layer.place_labels(drawing, spec, faults=faults)
    x0, y0 = labels_layer.engine_to_tikz_frame(drawing)
    # v1.7.6 §3.6-5：受控源控制端 nc1/nc2 在 grid 组装 device 字典时会丢
    # （grid 本轮冻结），emit 从 spec 网表按元件名回查。
    _nc_map = {}
    for _item in (spec.get("netlist") or []):
        if isinstance(_item, dict) and _item.get("name"):
            _nc_map[str(_item["name"])] = (
                str(_item.get("nc1") or _item.get("params", {}).get("nc1") or ""),
                str(_item.get("nc2") or _item.get("params", {}).get("nc2") or ""))

    def to_tikz(x, y):
        """唯一出口：engine(向下行号) → tikz(y 向上)。"""
        return (x - x0, (y - y0) * -1.0)

    def PT(p):
        t = to_tikz(p[0], p[1])
        return "(%.4f, %.4f)" % t

    lines = []
    lines.append("\\documentclass[border=2mm]{standalone}")
    lines.append("\\usepackage[european]{circuitikz}")
    lines.append("\\begin{document}")
    lines.append("\\scalebox{1.0000}{%%")
    _lw_pt = (GATE_STROKE_PT
              if drawing.get("layout_kind") == "digital_gates" else 0.4)
    lines.append("\\begin{circuitikz}[x=1cm,y=1cm,line width=%.2fpt]"
                 % _lw_pt)
    lines.append("  \\ctikzset{bipoles/length=1cm}")
    # v1.7.6：european 缺省 fuse 过小（探针实测），放大到可读
    lines.append("  \\ctikzset{bipoles/fuse/height=0.30}")
    lines.append("  \\ctikzset{bipoles/fuse/width=0.9}")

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

    # ---- 2 端元件（v1.7.1 A-fix：l=/a= 全量停用，标签统一走计划 \node）----
    # v1.7.6：按 kind 查表（修复大小写死键）；新增叠画与自绘两端件
    # （§3.5/V1/V6/V7 及受控源控制端）。几何约定：u=p1→p2 单位向量，
    # v=左手垂直向量；所有墨迹经 PT() 换算，斜置件同样成立。
    labeled_via_to = set()

    def _ax_uv(p1, p2):
        dx, dy = p2[0] - p1[0], p2[1] - p1[1]
        ln = math.hypot(dx, dy) or 1.0
        u = (dx / ln, dy / ln)
        return u, (-u[1], u[0])

    def _seg(a, b):
        lines.append("  \\draw %s -- %s;" % (PT(a), PT(b)))

    def _polyline(pts, close=False):
        coords = " -- ".join(PT(p) for p in pts)
        lines.append("  \\draw %s%s;" % (coords, " -- cycle" if close else ""))

    def _arc_pts(c, r, a0, a1, n=16):
        return [(c[0] + r * math.cos(math.radians(a0 + (a1 - a0) * i / n)),
                 c[1] + r * math.sin(math.radians(a0 + (a1 - a0) * i / n)))
                for i in range(n + 1)]

    def _emit_two_term_custom(kind, p1, p2, name):
        """§3.5 自绘两端件（circuitikz 老库无对应宏；几何进规范表形状定义）。"""
        u, v = _ax_uv(p1, p2)
        c = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)

        def at(a, b):
            return (c[0] + a * u[0] + b * v[0], c[1] + a * u[1] + b * v[1])

        if kind == "XTAL":
            # 两极板 + 中间矩形（GB/T 4728.4 晶体谐振器）
            _seg(p1, at(-0.18, 0))
            _seg(at(-0.18, -0.26), at(-0.18, 0.26))
            _seg(at(0.18, -0.26), at(0.18, 0.26))
            _polyline([at(-0.10, -0.16), at(0.10, -0.16), at(0.10, 0.16),
                       at(-0.10, 0.16)], close=True)
            _seg(at(0.18, 0), p2)
        elif kind == "DIAC":
            # 双向触发二极管：两只反向三角 + 中间双杠（GB/T 4728.5）
            _seg(p1, at(-0.34, 0))
            _polyline([at(-0.34, 0.16), at(-0.34, -0.16), at(-0.02, 0)],
                      close=True)
            _polyline([at(0.34, 0.16), at(0.34, -0.16), at(0.02, 0)],
                      close=True)
            _seg(at(-0.10, -0.20), at(-0.10, 0.20))
            _seg(at(0.10, -0.20), at(0.10, 0.20))
            _seg(at(0.34, 0), p2)
        elif kind == "D_tvs":
            # 双向稳压（TVS）：背靠背两三角 + 两端折钩杠（GB/T 4728.5）
            _seg(p1, at(-0.36, 0))
            _polyline([at(-0.36, 0.17), at(-0.36, -0.17), at(-0.05, 0)],
                      close=True)
            _polyline([at(0.36, 0.17), at(0.36, -0.17), at(0.05, 0)],
                      close=True)
            _seg(at(-0.44, -0.19), at(-0.44, 0.19))
            _seg(at(-0.44, 0.19), at(-0.36, 0.27))
            _seg(at(0.44, -0.19), at(0.44, 0.19))
            _seg(at(0.44, -0.19), at(0.36, -0.27))
            _seg(at(0.44, 0), p2)
        elif kind == "RES_LC":
            # 射频 LC 谐振器：方框内 L‖C（教材高频谐振回路盒）
            _seg(p1, at(-0.34, 0))
            _polyline([at(-0.34, -0.30), at(0.34, -0.30), at(0.34, 0.30),
                       at(-0.34, 0.30)], close=True)
            for idx in range(3):
                cx = -0.20 + 0.15 * idx
                _polyline(_arc_pts(at(cx, 0.12), 0.075, 0, 180))
            _seg(at(-0.14, -0.16), at(0.14, -0.16))
            _seg(at(-0.06, -0.26), at(-0.06, -0.06))
            _seg(at(0.06, -0.26), at(0.06, -0.06))
            _seg(at(0.34, 0), p2)
        elif kind == "JUMP":
            # 短路跳线：两焊点 + 跨接半弧
            _seg(p1, at(-0.16, 0))
            _polyline(_arc_pts(at(0, 0), 0.16, 0, 180))
            _seg(at(0.16, 0), p2)
            lines.append("  \\filldraw %s circle[radius=1.2pt];" % PT(at(-0.16, 0)))
            lines.append("  \\filldraw %s circle[radius=1.2pt];" % PT(at(0.16, 0)))
        elif kind in ("SAW", "VREF", "FILTER"):
            # 方框件：白底矩形盖住穿框引线 + 文字标记
            mark = {"SAW": "SAW", "VREF": "V$_{\\mathrm{REF}}$",
                    "FILTER": str((dev_params.get("mode") or "LP"))}[kind]
            lines.append("  \\node[rectangle, draw, fill=white, inner sep=0pt, "
                         "minimum width=%.2fcm, minimum height=%.2fcm] "
                         "at %s {%s};"
                         % (0.68, 0.52, PT(c), mark))
        elif kind == "TG":
            # 传输门（阎石数集）：对顶双三角 + 上下控制端 C/C̅
            _seg(p1, at(-0.34, 0))
            _polyline([at(-0.34, 0.30), at(-0.34, -0.30), at(0, 0)], close=True)
            _polyline([at(0.34, 0.30), at(0.34, -0.30), at(0, 0)], close=True)
            _seg(at(0.34, 0), p2)
            _seg(at(-0.17, 0.16), at(-0.17, 0.50))
            _seg(at(0.17, -0.16), at(0.17, -0.50))
            lines.append("  \\node at %s {\\tiny C};" % PT(at(-0.17, 0.62)))
            lines.append("  \\node at %s {\\tiny $\\overline{\\mathrm{C}}$};"
                         % PT(at(0.17, -0.62)))
        else:
            raise AssertionError("未注册的自绘两端件 %s" % kind)

    for dev in devices:
        kind = dev["kind"]
        name = dev["name"]
        pins = dev["pins"]
        dev_params = dev.get("params") or {}
        etype = dev["type"]
        if len(pins) < 2:
            continue
        p1, p2 = pins[0], pins[1]
        if kind in _TWO_TERM_CUSTOM:
            _emit_two_term_custom(kind, p1, p2, name)
            continue
        to_type = _TO_MAP.get(kind)
        if not to_type:
            node_type = _NODE_MAP.get(kind)
            if node_type:
                bc = dev["body_center"]
                dev_id = name.replace(".", "_")
                lines.append("  \\node[%s] (%s) at %s {};"
                             % (node_type, dev_id, PT(bc)))
                # v1.7.7：GB/T 4728.5 的双极型/场效应晶体管符号要带外圆，但
                # circuitikz 的 node[npn|pnp|nmos|…] 在 european 下只画本体。
                # 补同心圆 r=0.5 格（= 三条引脚到中心的距离，圆正好接在引线上）。
                if kind in _TRANSISTOR_KINDS:
                    lines.append("  \\draw %s circle (0.5);" % PT(bc))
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
        _ = orthogonal
        lines.append("  \\draw %s to[%s] %s;" % (PT(p1), to_type, PT(p2)))
        # ---- v1.7.6 叠画区（宏不够国标的部位按引线方向重画）----
        u, v = _ax_uv(p1, p2)
        c = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)

        def at(a, b):
            return (c[0] + a * u[0] + b * v[0], c[1] + a * u[1] + b * v[1])

        if to_type == "V":
            # V（GB/T 4728.3 理想电压源）：european to[V] 的杠不随引线方向转
            # （水平引线时杠与引线平行，探针 tex_p5 实测）——叠画白底圆盖住
            # 宏本体，再按垂直方向重画杠。
            lines.append("  \\draw %s node[circle, draw, fill=white, "
                         "inner sep=0pt, minimum size=0.72cm]{};" % PT(c))
            _seg(at(0, -0.34), at(0, 0.34))
        elif to_type == "cC":
            # V6：电解电容必须标极性 +（教材必标），+ 画在直板侧（pin1）
            lines.append("  \\node at %s {$+$};" % PT(at(-0.30, 0.30)))
        elif to_type == "american inductor" and kind == "L_core":
            # 磁芯：电感弧上方两条平行线（GB/T 4728.4 带磁芯）
            for off in (0.24, 0.34):
                _seg(at(-0.30, off), at(0.30, off))
        elif to_type == "american inductor" and kind == "L_var":
            # 可调电感：斜箭头（GB/T 4728.4 可变性限定符号）
            lines.append("  \\draw[->,>=stealth] %s -- %s;"
                         % (PT(at(-0.30, 0.34)), PT(at(0.28, 0.10))))
        elif to_type == "switch" and kind == "SW_push":
            # 按钮开关：闸刀上方按钮帽（GB/T 4728.7）
            _seg(at(0, 0.42), at(0, 0.62))
            _seg(at(-0.14, 0.62), at(0.14, 0.62))
        elif to_type == "cisource":
            # v1.7.5：受控电流源菱形+轴向箭头（european cisource 只画菱形+横杠）
            half = 0.11
            a0 = at(-half, 0)
            a1 = at(half, 0)
            if (a1[0] - a0[0]) * (p2[0] - p1[0]) + (a1[1] - a0[1]) * (p2[1] - p1[1]) < 0:
                a0, a1 = a1, a0              # 保证箭头指向 p2
            lines.append("  \\draw[->,>=stealth] %s -- %s;" % (PT(a0), PT(a1)))
            _nc1, _nc2 = _nc_map.get(name, ("", ""))
            if _nc1 or _nc2:
                # §3.6-5：VCCS 控制端开路标记——菱形两侧短开口 + +/−（电压控）
                _seg(at(0, 0.30), at(0, 0.58))
                _seg(at(0, -0.30), at(0, -0.58))
                lines.append("  \\node at %s {\\tiny $+$};" % PT(at(0, 0.74)))
                lines.append("  \\node at %s {\\tiny $-$};" % PT(at(0, -0.74)))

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
        if kind_name in _GLYPH_BLOCK_KINDS:
            lines.append("  %% UNSUPPORTED: %s type=%s" % (bname, btype))
            continue
        if btype == "Q":
            # B21-3：极性取 kind（QP 的 kind=Q_pnp，params 是空的——旧读法漏掉）
            polarity = (blk.get("params", {}).get("polarity")
                        or kind_name.partition("_")[2] or "npn")
            node_type = "pnp" if polarity == "pnp" else "npn"
            term_anchor = {"B": "B", "C": "C", "E": "E"}
            # v1.13.0 S1+：节点位置取布局记录的 glyph_center（唯一真源）；
            # 缺省才退回 C/E 中点。别用端子反推中心——端子一旦被锚点表
            # 带偏，字形会跟着漂（MUT-A3 的假绿就是这么来的）。
            if blk.get("glyph_center"):
                bc = blk["glyph_center"]
            else:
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
            if blk.get("glyph_center"):
                bc = blk["glyph_center"]
            else:
                ce = [terminals.get("D"), terminals.get("S")]
                ce = [t for t in ce if t]
                if ce:
                    bc = ((sum(t[0] for t in ce) / len(ce)),
                          (sum(t[1] for t in ce) / len(ce)))
        elif btype == "J":
            polarity = (blk.get("params", {}).get("polarity")
                        or kind_name.partition("_")[2] or "njfet")
            node_type = "pjfet" if polarity == "pjfet" else "njfet"
            term_anchor = {"G": "G", "D": "D", "S": "S"}
            if blk.get("glyph_center"):
                bc = blk["glyph_center"]
            else:
                ce = [terminals.get("D"), terminals.get("S")]
                ce = [t for t in ce if t]
                if ce:
                    bc = ((sum(t[0] for t in ce) / len(ce)),
                          (sum(t[1] for t in ce) / len(ce)))
        elif btype in ("U", "OPAMP"):
            node_type = "op amp"
            term_anchor = {"in1": "-", "in2": "+", "out": "out"}
            # v1.14.1 S9：布局交换了反馈输入到 −（上）侧时，锚点名同步反向。
            if blk.get("anchor_table"):
                term_anchor = {"in1": "+", "in2": "-", "out": "out"}
            # S5.2：字形中心 = 布局定型后由锚点端子反推的中心（唯一真值），
            # 不再用块框中心——插列把块拉宽时两者会差 0.5 格以上。
            if blk.get("glyph_center"):
                bc = blk["glyph_center"]

        # ---- v1.7.6 §3.5：半导体族（SCR/TRIAC/IGBT/光电三极管/耗尽 MOS）----
        # 复用 Q/M 的 B/C/E 端子几何（grid 已验证的正交布局），字形自绘；
        # flip（高侧管 e_up）与 mpl 的 orient 镜像同语义：字形整体上下镜像。
        semi_kind = kind_name if kind_name in ("SCR", "TRIAC", "IGBT", "Q_photo") else ""
        mos_d_kind = kind_name if kind_name in ("M_nmos_d", "M_pmos_d") else ""
        if (semi_kind or mos_d_kind) and btype in ("Q", "M"):
            # v1.13.0 S1：端子名随 kind 走（SCR=A/G/K、TRIAC=MT1/G/MT2、
            # IGBT=C/G/E、Q_photo=C/B/E、M_*_d=D/G/S）；按网表节点序取上/控/下。
            top_n, ctrl_n, bot_n = _syms.node_pin_names(kind_name) or ("C", "B", "E")
            ce_t = [terminals.get(top_n), terminals.get(bot_n)]
            ce_t = [t for t in ce_t if t]
            cx = sum(t[0] for t in ce_t) / len(ce_t)
            cy = sum(t[1] for t in ce_t) / len(ce_t)
            sgn = -1.0 if blk.get("flip") else 1.0
            bx_t = terminals.get(ctrl_n)

            def P_(dx, dy):
                """字形局部坐标（x 右正、y 上正）→ 引擎坐标 → PT。"""
                return PT((cx + dx, cy - sgn * dy))

            def seg_(a, b, arrow=False):
                style = "  \\draw[->,>=stealth] %s -- %s;" if arrow \
                    else "  \\draw %s -- %s;"
                lines.append(style % (a, b))

            if semi_kind == "SCR":
                # 阳极上 / 阴极下 / 门极左：空心三角（基边接阳极）+ 阴极杠
                seg_(PT(terminals[top_n]), P_(0, 0.50))
                lines.append("  \\draw %s -- %s -- %s -- cycle;"
                             % (P_(-0.26, 0.50), P_(0.26, 0.50), P_(0, 0.10)))
                seg_(P_(-0.26, 0.06), P_(0.26, 0.06))
                seg_(P_(0, 0.06), PT(terminals[bot_n]))
                seg_(PT(bx_t), P_(-0.12, 0))
                seg_(P_(-0.12, 0), P_(-0.12, 0.06))
            elif semi_kind == "TRIAC":
                seg_(PT(terminals[top_n]), P_(0, 0.45))
                lines.append("  \\draw %s -- %s -- %s -- cycle;"
                             % (P_(-0.26, 0.45), P_(0.26, 0.45), P_(0, 0.04)))
                lines.append("  \\draw %s -- %s -- %s -- cycle;"
                             % (P_(-0.26, -0.45), P_(0.26, -0.45), P_(0, -0.04)))
                seg_(PT(terminals[bot_n]), P_(0, -0.45))
                seg_(P_(-0.26, 0.02), P_(0.26, 0.02))
                seg_(P_(-0.26, -0.02), P_(0.26, -0.02))
                seg_(PT(bx_t), P_(-0.26, 0))
            elif semi_kind == "IGBT":
                # v1.7.8 A3：IGBT 同样补国标外圆（GB/T 4728.5）。62ebcbd 的
                # 白名单含 IGBT，但只在 _NODE_MAP 分支补了圆——自绘分支漏了，
                # 形状门 A3 断言在 v1.7.7 产物上正红于此。
                lines.append("  \\draw %s circle (0.5);" % PT((cx, cy)))
                seg_(PT(terminals[top_n]), P_(0, 0.42))
                seg_(P_(0, 0.42), P_(-0.06, 0.42))
                seg_(PT(bx_t), P_(-0.32, 0))
                seg_(P_(-0.32, -0.26), P_(-0.32, 0.26))
                seg_(P_(-0.24, -0.26), P_(-0.24, 0.26))
                seg_(P_(-0.06, 0.42), P_(-0.06, -0.42))
                seg_(P_(-0.06, -0.42), P_(0, -0.42))
                seg_(P_(0, -0.42), PT(terminals[bot_n]), arrow=True)
            elif semi_kind == "Q_photo":
                # 光电三极管：npn 字形 + 两束入射光箭头
                seg_(PT(terminals[top_n]), P_(0, 0.55))
                seg_(P_(-0.30, -0.28), P_(-0.30, 0.28))
                seg_(P_(-0.30, 0.18), P_(0, 0.55))
                seg_(P_(-0.30, -0.18), P_(0, -0.55))
                seg_(P_(0, -0.55), PT(terminals[bot_n]), arrow=True)
                seg_(PT(bx_t), P_(-0.30, 0))
                for ddx in (0.0, 0.14):
                    seg_(P_(-0.62 + ddx, 0.62), P_(-0.40 + ddx, 0.40), arrow=True)
            elif mos_d_kind == "M_nmos_d":
                # 耗尽型：沟道实线 + 沟道中部衬底箭头（N 朝内）
                seg_(PT(terminals[top_n]), P_(0, 0.45))
                seg_(P_(0, 0.45), P_(-0.06, 0.45))
                seg_(P_(-0.06, 0.45), P_(-0.06, -0.45))
                seg_(P_(0, -0.45), P_(-0.06, -0.45))
                seg_(P_(0, -0.45), PT(terminals[bot_n]))
                seg_(PT(bx_t), P_(-0.30, 0))
                seg_(P_(-0.30, -0.26), P_(-0.30, 0.26))
                seg_(P_(0.22, 0), P_(-0.04, 0), arrow=True)
            elif mos_d_kind == "M_pmos_d":
                seg_(PT(terminals[top_n]), P_(0, 0.45))
                seg_(P_(0, 0.45), P_(-0.06, 0.45))
                seg_(P_(-0.06, 0.45), P_(-0.06, -0.45))
                seg_(P_(0, -0.45), P_(-0.06, -0.45))
                seg_(P_(0, -0.45), PT(terminals[bot_n]))
                seg_(PT(bx_t), P_(-0.30, 0))
                seg_(P_(-0.30, -0.26), P_(-0.30, 0.26))
                seg_(P_(-0.04, 0), P_(0.22, 0), arrow=True)
            continue

        if btype == "J":
            # v1.17：JFET 自绘（GB/T 4728.5）——circuitikz 的 njfet/pjfet 默认
            # 只有一条栅条，D/S 直接接在栅条上、栅极箭头压在圆边上，不是
            # 国标 JFET。自绘：沟道竖线 + 平行栅条（留缝）+ D 上/S 下 +
            # 极性箭头（N 指向栅条 / P 背离）。字形局部坐标恒为 D 上；
            # 需要镜像时用 NATIVE_C_DOWN 同源开关翻 y。
            _pol = (blk.get("params", {}).get("polarity")
                    or ("pjfet" if kind_name == "J_pjfet" else "njfet"))
            _jshape = "pjfet" if _pol == "pjfet" else "njfet"
            flip = bool(blk.get("flip"))
            _native_down = bool(_syms.NATIVE_C_DOWN.get(_jshape, False))
            mirror = bool(flip != _native_down)
            if _MUT_MIRROR_FLIP:
                mirror = not mirror
            # 字形局部坐标恒为 D 上；pjfet 原生 D 在下，先按原生符号翻一次，
            # 再按 yscale 镜像翻一次——两次异或才是最终方向（与锚点表同源）。
            sgn = -1.0 if (_native_down != mirror) else 1.0

            def PJ(dx, dy):
                return PT((bc[0] + dx, bc[1] - sgn * dy))

            lines.append("  \\draw %s circle (0.5);" % PT(bc))
            # 沟道 1.6× 加粗（与 mpl 字形同口径）
            lines.append("  \\draw[line width=0.64pt] %s -- %s;"
                         % (PJ(0.0, -0.42), PJ(0.0, 0.42)))
            lines.append("  \\draw %s -- %s;"
                         % (PJ(-0.28, -0.28), PJ(-0.28, 0.28)))
            lines.append("  \\draw %s -- %s;"
                         % (PJ(-0.70, 0.0), PJ(-0.28, 0.0)))
            lines.append("  \\draw %s -- %s;"
                         % (PJ(0.0, 0.42), PJ(0.0, 0.55)))
            lines.append("  \\draw %s -- %s;"
                         % (PJ(0.0, -0.42), PJ(0.0, -0.55)))
            if _jshape == "pjfet":
                # P：箭头尖端朝左（背离沟道）
                lines.append("  \\draw[->,>=stealth] %s -- %s;"
                             % (PJ(-0.34, 0.0), PJ(-0.54, 0.0)))
            else:
                # N：箭头尖端朝右（指向栅条）
                lines.append("  \\draw[->,>=stealth] %s -- %s;"
                             % (PJ(-0.54, 0.0), PJ(-0.32, 0.0)))
            continue

        if node_type:
            # v1.7.2 T2：高侧管翻转（grid place_blocks 的 e_up）必须落实到
            # 符号。v1.13.0 S1+ 修正：不能无条件 `yscale=-1`——circuitikz 的
            # p 型（pnp/pmos/pjfet）原生 C/D 就在下方，原生朝向已经等于
            # "E/S 在上"；再翻一次会把 C/E 对调（G18 QP 的引线因此纵贯
            # 整个晶体管）。镜像开关 = flip != NATIVE_C_DOWN[shape]：
            #   npn flip=T → 翻；pnp flip=T → 不翻；pnp flip=F → 翻。
            flip = bool(blk.get("flip"))
            mirror = bool(flip != _syms.NATIVE_C_DOWN.get(node_type, False))
            # v1.14.0 S5.3d：仅发射端镜像取反的变异开关（MUT-A4'）。
            # 不改锚点表——否则 grid 与 emit 同读一张表，变异会两边一起动，
            # 死变异伪装成绿（lead 实测）。
            if _MUT_MIRROR_FLIP:
                mirror = not mirror
            lines.append("  \\node[%s%s] (%s) at %s {};"
                         % (node_type, ", yscale=-1" if mirror else "",
                            bname, PT(bc)))
            # ---- v1.7.6 叠画：circuitikz 形状缺的国标要素 ----
            # v1.7.7 外圆：GB/T 4728.5 的晶体管符号带外圆，circuitikz 的
            # node[npn|pnp|nmos|…] 在 european 下只画本体 —— 补同心圆。
            # 半径 0.5 格 = 三条引脚到中心的距离，圆正好落在引线端上。
            # flip 时圆心不变（圆对称），故无需镜像处理。
            if kind_name in _TRANSISTOR_KINDS:
                lines.append("  \\draw %s circle (0.5);" % PT(bc))
            if btype == "M" and kind_name in ("M_nmos", "M_pmos"):
                # §3.6-3：MOS 衬底箭头（circuitikz nmos/pmos 不画 B）——
                # 沟道在节点中心列：N 沟道箭头指向沟道（朝内），P 朝外。
                if kind_name == "M_nmos":
                    lines.append("  \\draw[->,>=stealth] %s -- %s;"
                                 % (PT((bc[0] + 0.26, bc[1])),
                                    PT((bc[0] + 0.02, bc[1]))))
                else:
                    lines.append("  \\draw[->,>=stealth] %s -- %s;"
                                 % (PT((bc[0] + 0.02, bc[1])),
                                    PT((bc[0] + 0.26, bc[1]))))
            elif btype in ("U", "OPAMP") and kind_name == "Diff":
                # §3.5 #39：差分放大器 = 运放三角 + A_d
                lines.append("  \\node at %s {\\tiny A$_d$};"
                             % PT((bc[0] + 0.10, bc[1])))
            elif btype in ("U", "OPAMP") and kind_name == "CMP":
                # §3.5 #40：比较器 = 运放三角 + 输出侧数字小三角
                lines.append("  \\draw %s -- %s -- %s -- cycle;"
                             % (PT((bc[0] + 0.04, bc[1] - 0.13)),
                                PT((bc[0] + 0.04, bc[1] + 0.13)),
                                PT((bc[0] + 0.24, bc[1]))))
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
            # v1.13.0 S1+：运放自动布局的端子仍在分配框角点（in1/in2 = 上下
            # 角、out = 右边中点）。旧 L 形引线"先水平到中心列、再竖直进中心"
            # 会纵贯三角（G24 的"框"就是这两条引线）。现在引线由布局器作为
            # **声明导线**下发（schematic_grid 的 anchor_leads：先平移到真实
            # 锚点列、再落到 -/+ 锚点），这里不再重复画，避免双墨迹。
            if blk.get("anchor_exact"):
                # S5.2：布局端子已经落在字形锚点上（Q/M/J/U），引线终点就是
                # 端子本身，无需再发 `\draw (tpos) -- (node.anchor)`——那会变成
                # 零长线段，oracle 的 1pt 容差会把它当成"任意共线点都在段上"，
                # 例如 G1 的 Q1.C 与顶部走线就会被误并成同一分量。
                continue
            if node_type == "op amp" and not blk.get("exact_anchors"):
                continue
            for tname, tpos in terminals.items():
                # grid 对 Q/M/J 统一用 B/C/E 端子名；形状锚点名 npn 是
                # B/C/E，MOS/JFET 是 G/D/S——先归一到形状锚点名。
                shape_tname = tname
                if btype in ("M", "J"):
                    shape_tname = {"B": "G", "C": "D", "E": "S"}.get(tname, tname)
                anchor = term_anchor.get(shape_tname)
                if anchor and (node_type != "op amp"
                               or blk.get("exact_anchors")):
                    # v1.11.0 S8：模板把端子放在运放真实锚点上（exact_anchors），
                    # 引线可走锚点式；自动布局端子在外接框角上仍走数值路由。
                    # v1.13.0 S1+：M/J 的 D/S 也归入锚点式——端子坐标已取
                    # schematic_symbols.TIKZ_ANCHORS 的实测锚点，引线长度 0，
                    # 正交是恒等式。旧数值停点（stop = (bc[0], -bc[1]+±0.5573)）
                    # 三错叠加：漏 to_tikz 平移（半格）、D/S 符号取反、0.5573
                    # 是 npn 常数而 MOS/JFET 实测 0.7701 → G2/G6/G16 引线
                    # 纵贯字形并互相交叉（墨迹 X）。不许再补常数。
                    lines.append("  \\draw %s -- (%s.%s);"
                                 % (PT(tpos), bname, anchor))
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

        # ---- v1.7.6 §3.6-2：flags 驱动的端子标记（invert=反相小圆 d=0.12 格，
        # clk=块内侧时钟三角）——单一机制，门/DFF/新数字块共用。----
        def _emit_pin_marks(pin_kind):
            try:
                defs = _syms.pin_defs(pin_kind)
            except Exception:
                return
            byname = {d["name"]: d for d in defs}
            for tname, tpos in terminals.items():
                d = byname.get(tname)
                if not d:
                    continue
                if "invert" in d["flags"]:
                    lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                                 "minimum size=0.12cm]{};" % PT(tpos))
                if "clk" in d["flags"]:
                    dx = bc[0] - tpos[0]
                    dy = bc[1] - tpos[1]
                    dl = math.hypot(dx, dy) or 1.0
                    ux, uy = dx / dl, dy / dl
                    vx, vy = -uy, ux
                    tip = (tpos[0] + ux * 0.24, tpos[1] + uy * 0.24)
                    b1 = (tpos[0] + ux * 0.06 + vx * 0.09,
                          tpos[1] + uy * 0.06 + vy * 0.09)
                    b2 = (tpos[0] + ux * 0.06 - vx * 0.09,
                          tpos[1] + uy * 0.06 - vy * 0.09)
                    lines.append("  \\draw %s -- %s -- %s -- cycle;"
                                 % (PT(tip), PT(b1), PT(b2)))

        # ---- v1.7.6 §3.6-5：受控源四分（块形 E/F/H；G 为两端件在器件循环）----
        if btype in ("E", "F", "H"):
            cx, cy = bc
            dd = 0.42
            nv, sv = (cx, cy - dd), (cx, cy + dd)
            wv, ev = (cx - dd, cy), (cx + dd, cy)
            for aa, bb in ((nv, wv), (wv, sv), (sv, ev), (ev, nv)):
                lines.append("  \\draw %s -- %s;" % (PT(aa), PT(bb)))
            targets = {"in1": (cx - dd / 2, cy - dd / 2),
                       "in2": (cx - dd / 2, cy + dd / 2),
                       "out": (cx + dd / 2, cy - dd / 2),
                       "dout": (cx + dd / 2, cy + dd / 2)}
            for tname, tpos in terminals.items():
                tgt = targets.get(tname)
                if not tgt:
                    continue
                if abs(tpos[1] - tgt[1]) <= EPS:
                    arrow = (tname == "in1" and btype in ("F", "H"))
                    if arrow:
                        lines.append("  \\draw[->,>=stealth] %s -- %s;"
                                     % (PT(tpos), PT(tgt)))
                    else:
                        lines.append("  \\draw %s -- %s;" % (PT(tpos), PT(tgt)))
                else:
                    midp = (tgt[0], tpos[1])
                    lines.append("  \\draw %s -- %s;" % (PT(tpos), PT(midp)))
                    arrow = (tname == "in1" and btype in ("F", "H"))
                    if arrow:
                        lines.append("  \\draw[->,>=stealth] %s -- %s;"
                                     % (PT(midp), PT(tgt)))
                    else:
                        lines.append("  \\draw %s -- %s;" % (PT(midp), PT(tgt)))
            if btype in ("E", "H"):
                # 电压源输出极性（菱形内右侧 +/−）
                lines.append("  \\node at %s {\\tiny $+$};"
                             % PT((cx + 0.16, cy - 0.14)))
                lines.append("  \\node at %s {\\tiny $-$};"
                             % PT((cx + 0.16, cy + 0.14)))
            if btype == "E":
                # 压控：控制端开口 +/−（左侧）
                lines.append("  \\node at %s {\\tiny $+$};"
                             % PT((cx - 0.30, cy - 0.26)))
                lines.append("  \\node at %s {\\tiny $-$};"
                             % PT((cx - 0.30, cy + 0.26)))
            if btype == "F":
                # 流控电流源：菱形内竖直箭头（输出电流方向）
                lines.append("  \\draw[->,>=stealth] %s -- %s;"
                             % (PT((cx, cy - 0.18)), PT((cx, cy + 0.18))))
            continue

        # ---- v1.7.6 §3.5：变压器/排阻/混频器/排针（自绘字形 + 正交引线）----
        if btype in ("TRANSFORMER", "TRANSFORMER_RF"):
            cx, cy = bc
            for sx in (-0.20, 0.20):
                lines.append("  \\draw %s -- %s;"
                             % (PT((cx + sx, cy - 0.42)), PT((cx + sx, cy + 0.42))))
                for idx in range(3):
                    cyy = cy - 0.24 + 0.24 * idx
                    rr = 0.11
                    if sx < 0:
                        angs = (0, 180)
                    else:
                        angs = (180, 360)
                    pts = [(cx + sx + rr * math.cos(math.radians(
                        angs[0] + (angs[1] - angs[0]) * i / 12)),
                        cyy + rr * math.sin(math.radians(
                            angs[0] + (angs[1] - angs[0]) * i / 12)))
                        for i in range(13)]
                    lines.append("  \\draw %s;"
                                 % " -- ".join(PT(p) for p in pts))
            if btype == "TRANSFORMER":
                lines.append("  \\draw %s -- %s;"
                             % (PT((cx - 0.06, cy - 0.42)), PT((cx - 0.06, cy + 0.42))))
                lines.append("  \\draw %s -- %s;"
                             % (PT((cx + 0.06, cy - 0.42)), PT((cx + 0.06, cy + 0.42))))
            for tname, tpos in terminals.items():
                bus_x = cx - 0.20 if tname in ("in1", "in2") else cx + 0.20
                bus_y = cy - 0.42 if tname in ("in1", "q") else cy + 0.42
                if abs(tpos[1] - bus_y) <= EPS:
                    lines.append("  \\draw %s -- %s;" % (PT(tpos), PT((bus_x, bus_y))))
                else:
                    lines.append("  \\draw %s -- %s -- %s;"
                                 % (PT(tpos), PT((bus_x, tpos[1])), PT((bus_x, bus_y))))
            continue
        if btype == "R_ARRAY":
            cx, cy = bc
            lines.append("  \\node[rectangle, draw, inner sep=0pt, "
                         "minimum width=%.2fcm, minimum height=%.2fcm] (%s) "
                         "at %s {};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc)))
            for idx in range(4):
                x0 = cx - 0.36 + 0.24 * idx
                lines.append("  \\draw %s -- %s -- %s -- %s -- cycle;"
                             % (PT((x0, cy - 0.14)), PT((x0 + 0.12, cy - 0.14)),
                                PT((x0 + 0.12, cy + 0.14)), PT((x0, cy + 0.14))))
            for tname, tpos in terminals.items():
                idx = {"d0": 0, "q0": 0, "d1": 1, "q1": 1,
                       "d2": 2, "q2": 2, "d3": 3, "q3": 3}.get(tname, 0)
                box_x = cx - 0.36 + 0.24 * idx
                door_x = box_x if tname.startswith("d") else box_x + 0.12
                if abs(tpos[1] - cy) <= EPS:
                    lines.append("  \\draw %s -- %s;" % (PT(tpos), PT((door_x, cy))))
                else:
                    lines.append("  \\draw %s -- %s -- %s;"
                                 % (PT(tpos), PT((door_x, tpos[1])),
                                    PT((door_x, cy))))
            continue
        if btype == "MIXER_RING":
            lines.append("  \\node[circle, draw, inner sep=0pt, "
                         "minimum size=0.62cm] (%s) at %s {$\\times$};"
                         % (bname, PT(bc)))
            cx, cy = bc
            for tname, tpos in terminals.items():
                dx = cx - tpos[0]
                dy = cy - tpos[1]
                if abs(dx) <= EPS or abs(dy) <= EPS:
                    lines.append("  \\draw %s -- %s;" % (PT(tpos), PT((cx, cy))))
                else:
                    lines.append("  \\draw %s -- %s -- %s;"
                                 % (PT(tpos), PT((cx, tpos[1])), PT((cx, cy))))
            continue
        if btype == "HEADER":
            cx, cy = bc
            lines.append("  \\node[rectangle, draw, inner sep=0pt, "
                         "minimum width=%.2fcm, minimum height=%.2fcm] (%s) "
                         "at %s {};"
                         % (0.84, 0.44, bname, PT((cx, cy - 0.12))))
            for tname, tpos in terminals.items():
                lines.append("  \\draw %s -- %s;"
                             % (PT(tpos), PT((tpos[0], cy - 0.12 + 0.22))))
            continue

        # ---- v1.7.6 §3.5：数字块标记（DLatch/TFF/RS/DEC/ENC/HA/FA/SRG/
        # RAM/JKFF/MEM）——矩形 + 内部标记 + 端子名 + flags 端子标记 ----
        block_mark = _BLOCK_MARK_TEX.get(btype)
        if block_mark:
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), block_mark))
            for tname, tpos in terminals.items():
                side = _rect_anchor(tpos, rect)
                lx, ly = tpos
                if side == "west":
                    lx += 0.14
                elif side == "east":
                    lx -= 0.14
                elif side == "north":
                    ly += 0.14
                else:
                    ly -= 0.14
                lines.append("  \\node[font=\\tiny, anchor=%s] at %s {%s};"
                             % (side, PT((lx, ly)), str(tname).upper()))
            _emit_pin_marks(blk.get("kind") or "")
            # v1.9.0 D2（E6/E7）：spec 驱动的极性泡（同 TRI/DFF/COUNTER 分支）
            for _tname, _bpos in _seq_bubble_positions(blk, spec, terminals):
                lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                             "minimum size=0.12cm]{};" % PT(_bpos))
            # 端子短引线**朝外 0.16 格**（lead：旧口径朝内，墨迹穿框 0.15 格）。
            for tname, tpos in terminals.items():
                side = _rect_anchor(tpos, rect)
                if side == "west":
                    inset = (tpos[0] - 0.16, tpos[1])
                elif side == "east":
                    inset = (tpos[0] + 0.16, tpos[1])
                elif side == "north":
                    inset = (tpos[0], tpos[1] - 0.16)
                else:
                    inset = (tpos[0], tpos[1] + 0.16)
                lines.append("  \\draw %s -- %s;" % (PT(tpos), PT(inset)))
            continue

        gate_op = _GATE_OP_TEX.get(btype)
        if gate_op:
            if drawing.get("layout_kind") in ("digital_gates",
                                              "digital_seq"):
                # v1.10.0 T8：门形由皮肤表决定（默认 ANSI/IEEE 异形，
                # gate_style="iec" 退回矩形+体内运算符）。一处开关、一张表，
                # 不写两套发射逻辑。所有轮廓由本发射器画成折线——
                # 不许用 ieeestd 现成符号（那样 SVG 里量不到）。
                import gate_skins
                _style = gate_skins.normalize_skin(spec.get("gate_style"))
                geo = gate_skins.geometry(_style, btype)
                if _style == "iec" and not FORCE_ANSI_INK:
                    lines.append("  \\node[rectangle, draw, inner sep=0pt, "
                                 "minimum width=%.2fcm, minimum height=%.2fcm] "
                                 "(%s) at %s {%s};"
                                 % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                                    bname, PT(bc), gate_op))
                else:
                    # 注意：不能复用外层 x0/y0（to_tikz 的闭包变量），
                    # 否则后续所有 PT 都会按门体左上角重新偏移（曾实测）
                    # 门体（皮肤高）在 IEC 槽内垂直居中：rect 是槽位，
                    # 异形比对槽矮（NOT 0.56 vs 0.70），必须按槽心对齐
                    gx0 = rect[0]
                    gy0 = (rect[1] + rect[3]) / 2.0 - geo["h"] / 2.0
                    for _pts in geo["paths"]:
                        if len(_pts) < 2:
                            continue
                        coords = " -- ".join(
                            PT((gx0 + p[0], gy0 + p[1])) for p in _pts)
                        # 线宽 0.9pt：与导线/引线同一 `line width`（任务书
                        # §8.2-1；旧 1.0pt 与 0.4pt 默认线宽拼在一起像两套图）；
                        # 保证标定/墨迹端点相接（0.4pt 会在侧写中心线留缝）
                        _bw = (GATE_STROKE_PT if GATE_BODY_STROKE_PT is None
                               else GATE_BODY_STROKE_PT)
                        lines.append("  \\draw[line width=%.2fpt] %s;"
                                     % (_bw, coords))
                    # 端子到轮廓的短引线：端子统一落在槽位左边界，OR/XOR
                    # 的输入在符号内收 2u → 补一段水平引线接到轮廓上，
                    # 保证"引脚端点有墨迹"且网表连通（实测缺此段 E4 假红）。
                    for _pin, _tpos in terminals.items():
                        if _pin == "out":
                            continue
                        _lp = geo["pins"].get(_pin) or geo["pins"].get("in")
                        if _lp is None:
                            continue
                        _bx = gx0 + _lp[0]
                        if abs(_tpos[0] - _bx) > 1e-6:
                            lines.append("  \\draw %s -- %s;"
                                         % (PT(_tpos), PT((_bx, _tpos[1]))))
                    if geo["bubble"]:
                        _bx, _by, _br = geo["bubble"]
                        _a = (gx0 + geo["w"], gy0 + _by)
                        _b = (gx0 + _bx - _br, gy0 + _by)
                        if abs(_a[0] - _b[0]) > 1e-6:
                            lines.append("  \\draw %s -- %s;"
                                         % (PT(_a), PT(_b)))
                if geo["bubble"]:
                    _bx, _by, _br = geo["bubble"]
                    # 泡心必须按**门体**左上角（gy0）落位：NOT 体高 0.56
                    # 比槽矮，用 rect[1]（槽顶）会把泡抬高 0.07 格（实测）
                    _gy = (rect[1] + rect[3]) / 2.0 - geo["h"] / 2.0
                    lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                                 "minimum size=%.4fcm]{};"
                                 % (PT((rect[0] + _bx, _gy + _by)),
                                    2.0 * _br))
                continue
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), gate_op))
            # v1.11.0 S11：非 digital_gates 布局（符号校样/模拟块）的矩形门
            # 也要画输出反相泡——否则 NAND 与 AND 在符号校样里字节同形，
            # S2「易混符号」判据会把它当"泡没画"的事故（实测 0.000）。
            if btype in ("NAND", "NOR", "XNOR", "NOT"):
                # 符号校样格是 2×7 的大块，0.14cm 泡缩到 96px 后只剩 1px；
                # 用 0.24cm 直径，保证 S2 缩略图能看出泡（AND≠NAND）。
                _r = 0.12
                _oy = terminals.get("out", (rect[2], bc[1]))[1]
                lines.append("  \\draw %s node[circle, draw, fill=white, "
                             "inner sep=0pt, minimum size=%.3fcm]{};"
                             % (PT((rect[2] + _r, _oy)), 2.0 * _r))
            # v1.7.6：反相小圆改由 pin flags 驱动（§3.6-2，d=0.12 格）
            _emit_pin_marks(blk.get("kind") or "")
            _emit_rect_leads()
            continue
        if btype in ("TRI", "DFF", "COUNTER", "MUX"):
            inner = {"TRI": "$\\nabla$", "DFF": "",
                     "COUNTER": "CTR", "MUX": "MUX"}[btype]
            lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                         "minimum height=%.2fcm] (%s) at %s {%s};"
                         % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                            bname, PT(bc), inner))
            # v1.7.6：DFF 时钟标记由 flags 驱动（时钟三角 + qn 反相圆），
            # 替换旧的文本 ">"（§3.6-2 判据：无时钟三角即红）
            _emit_pin_marks(blk.get("kind") or "")
            # v1.9.0 D2（E6/E7）：spec 驱动的极性泡——negedge 时钟泡 +
            # active_low 声明脚泡（未声明脚一律无泡）
            for _tname, _bpos in _seq_bubble_positions(blk, spec, terminals):
                lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                             "minimum size=0.12cm]{};" % PT(_bpos))
            _emit_rect_leads()
            # 端子短引线**朝外 0.16 格**（lead 本轮：旧口径朝内，墨迹穿过框线
            # 0.15 格，属"线穿过笔画"）。朝外仍给 sidecar 一个端点来源，
            # 墨迹止于框线（框=分配框，inner sep=0）。
            for tname, tpos in terminals.items():
                side = _rect_anchor(tpos, rect)
                if side == "west":
                    inset = (tpos[0] - 0.16, tpos[1])
                elif side == "east":
                    inset = (tpos[0] + 0.16, tpos[1])
                elif side == "north":
                    inset = (tpos[0], tpos[1] - 0.16)
                else:
                    inset = (tpos[0], tpos[1] + 0.16)
                lines.append("  \\draw %s -- %s;" % (PT(tpos), PT(inset)))
            continue
        if btype == "SUM":
            r = 0.6
            bcx, bcy = bc
            lines.append("  \\node[circle, draw, minimum size=%.2fcm, "
                         "inner sep=0pt] (%s) "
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
                    # 圆边水平可达：落到圆周同高度的点（不是块边的 cx±r），
                    # 否则引线停在圆外 0.2+ 格（lead F-4：脚必须落圆周）
                    _dyc = tpos[1] - bcy
                    _hx = math.sqrt(max(r * r - _dyc * _dyc, 0.0))
                    tt = to_tikz(bcx - _hx if on_left else bcx + _hx,
                                 tpos[1])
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
        # inner sep=0pt：TikZ 默认 inner sep=0.3333em≈3.3pt 会把画出的框
        # 比分配框放大一圈，引线端点（在分配框边）就"穿进框内 1.5mm"，
        # 侧车与墨迹差 4pt（lead 本轮 L4 实测）。钉死 0 后框=分配框。
        lines.append("  \\node[rectangle, draw, minimum width=%.2fcm, "
                     "minimum height=%.2fcm, inner sep=0pt] (%s) at %s {%s};"
                     % ((rect[2] - rect[0]), (rect[3] - rect[1]),
                        bname, PT(bc), _tex_escape(blk["name"])))
        _emit_rect_leads()
        continue

    # ---- 地符号（挂线已入 runs；单次翻转）----
    if ground_hook and ground:
        _xt, _yt, x_s, y_s = ground_hook
        lines.append("  \\draw %s node[ground]{};" % PT((x_s, y_s)))

    # ---- v1.13.0 EDA S1：电源端口（RULE-1）----
    # VCC=上箭头 + 网名，GND=三横线；端口落在 riser 末端（已在 wires 里），
    # 因此符号墨迹与导线墨迹相接，且不再充当"页面边框"。
    for _pp in drawing.get("power_ports") or []:
        _pos = _pp.get("pos")
        if not _pos:
            continue
        # v1.16 Step1b：真横轨已画，数据条目全保留但可视字形只画 vis=True
        # 的一个（每电源网最左端口），避免支路顶端密布 VCC/GND 符号。
        if _pp.get("vis") is False:
            continue
        if _pp.get("kind") == "vcc":
            lines.append("  \\draw %s node[vcc]{};" % PT(_pos))
        else:
            lines.append("  \\draw %s node[ground]{};" % PT(_pos))

    # ---- S8（lead ②）：折行同名网标（两架靠名字等电位，不画跨架干线）----
    for _nl in drawing.get("net_labels") or []:
        _pos = _nl.get("pos")
        if not _pos:
            continue
        # v1.15.0 D-002：src=D 的口袋隔断网标已由 place_labels 作一等标签
        # （kind=netname）统一绘制并参与避让/判据，这里不再重复画。
        if str(_nl.get("src")) == "D":
            continue
        _anc = "south east" if _nl.get("src") == "L" else "south west"
        lines.append("  \\node[anchor=%s, font=\\scriptsize, inner sep=1pt] "
                     "at %s {%s};  %% net-label %s"
                     % (_anc, PT(_pos), _tex_escape(str(_nl["text"])),
                        _tex_escape(str(_nl.get("net")))))

    # ---- v1.7.6 §3.5：标记类（Rail/TP/Probe/NC）——按节点坐标落墨 ----
    for mk in drawing.get("markers") or []:
        pos = (drawing.get("nodes") or {}).get(mk["node"])
        if not pos:
            continue
        mk_kind = mk["kind"]
        mk_label = str(mk["name"])
        if mk_kind == "Rail":
            # 电源轨标记：竖引线 + 横杠 + 网名（GB/T 4728.3）
            lines.append("  \\draw %s -- %s;"
                         % (PT(pos), PT((pos[0], pos[1] - 0.42))))
            lines.append("  \\draw %s -- %s;"
                         % (PT((pos[0] - 0.26, pos[1] - 0.42)),
                            PT((pos[0] + 0.26, pos[1] - 0.42))))
            lines.append("  \\node[anchor=south, font=\\tiny] at %s {%s};"
                         % (PT((pos[0], pos[1] - 0.50)), mk_label))
        elif mk_kind == "TP":
            # 测试点：短引线 + 开口小圆 + 位号
            lines.append("  \\draw %s -- %s;"
                         % (PT(pos), PT((pos[0] + 0.26, pos[1] - 0.20))))
            lines.append("  \\draw %s node[circle, draw, inner sep=0pt, "
                         "minimum size=0.22cm]{};"
                         % PT((pos[0] + 0.34, pos[1] - 0.26)))
            lines.append("  \\node[font=\\tiny] at %s {%s};"
                         % (PT((pos[0] + 0.34, pos[1] - 0.52)), mk_label))
        elif mk_kind == "Probe":
            # 探针：短引线 + 实心圆 + 针头斜杠
            lines.append("  \\draw %s -- %s;"
                         % (PT(pos), PT((pos[0] + 0.26, pos[1] - 0.20))))
            lines.append("  \\draw %s node[circle, draw, fill=black, "
                         "inner sep=0pt, minimum size=0.18cm]{};"
                         % PT((pos[0] + 0.34, pos[1] - 0.26)))
            lines.append("  \\draw %s -- %s;"
                         % (PT((pos[0] + 0.34, pos[1] - 0.26)),
                            PT((pos[0] + 0.58, pos[1] - 0.44))))
            lines.append("  \\node[font=\\tiny] at %s {%s};"
                         % (PT((pos[0] + 0.42, pos[1] - 0.62)), mk_label))
        elif mk_kind == "NC":
            # NC / 不连接：短引线 + 叉
            lines.append("  \\draw %s -- %s;"
                         % (PT(pos), PT((pos[0] + 0.22, pos[1] - 0.12))))
            lines.append("  \\draw %s -- %s;"
                         % (PT((pos[0] + 0.14, pos[1] - 0.28)),
                            PT((pos[0] + 0.44, pos[1] + 0.02))))
            lines.append("  \\draw %s -- %s;"
                         % (PT((pos[0] + 0.14, pos[1] + 0.02)),
                            PT((pos[0] + 0.44, pos[1] - 0.28))))

    # ---- 结点圆点（≥3 支：共享 junction_dots 同一口径）----
    # v1.9.0 E3：门级图结点黑点半径 0.07 格（判据下限 0.06 格）；其余图
    # 维持 1.6pt（sidecar 圆点标定的滤波区间与其绑定，不许动）。
    if drawing.get("layout_kind") == "digital_gates":
        # v1.11.0 S2b（§8.2-1）：结点半径 2.6pt，与 0.9pt 线宽同一视觉量级
        _dot_radius = "2.6pt"
    else:
        _dot_radius = "1.6pt"
    for k in labels_layer.junction_dots(drawing):
        lines.append("  \\filldraw %s circle[radius=%s];" % (PT(k), _dot_radius))

    # ---- 开路端子 / 端口（标记；名字标签属于计划）----
    # 有 port_names 的开放端不再画无名 ocirc（避免"小圆圈+短线"看不出含义）
    _named_open = {str(p.get("node")) for p in ports if not p.get("pin")}
    for op in opens:
        if str(op.get("node")) in _named_open:
            continue
        lines.append("  \\draw %s node[ocirc]{};" % PT(op["pos"]))
    for port in ports:
        if not port.get("pin") and port.get("name"):
            continue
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
        _lbpt = _label_pt * float(lb.get("size_scale") or 1.0)
        _lbfont = _font if abs(_lbpt - _label_pt) < 1e-9 else \
            ",font=\\fontsize{%g}{%g}\\selectfont" % (_lbpt, _lbpt * 1.2)
        meta = "%% B20L owner=%s kind=%s anchor=%s" % (lb["owner"],
                                                       lb["kind"],
                                                       lb["anchor"])
        lines.append("  \\node[anchor=center%s%s] at (%.4f, %.4f) {%s};  %s"
                     % (rot, _lbfont, t[0], t[1], lb["text"], meta))

    # S6（lead D12）：标题在 circuitikz 画面内渲染（ASCII；离线缓存无 CJK）。
    # 之前 title 被静默丢弃 → F1/F2 逐字节相同（42 个文件只有 41 张图）。
    _title = str(spec.get("title") or "").strip()
    if _title:
        _xs, _ys = [], []
        for dev in devices:
            for p in dev.get("pins") or []:
                _xs.append(p[0])
                _ys.append(p[1])
        for blk in blocks:
            r = blk["rect"]
            _xs.extend((r[0], r[2]))
            _ys.extend((r[1], r[3]))
            for p in (blk.get("terminals") or {}).values():
                _xs.append(p[0])
                _ys.append(p[1])
        for pts, _n, _o in all_runs:
            for p in pts:
                _xs.append(p[0])
                _ys.append(p[1])
        if _xs and _ys:
            _mid = (min(_xs) + max(_xs)) / 2.0 - x0
            _bot = -(max(_ys) - y0) - 0.9
            _safe = (_title.replace("\\", "\\textbackslash{}")
                     .replace("{", "\\{").replace("}", "\\}")
                     .replace("&", "\\&").replace("%", "\\%")
                     .replace("_", "\\_").replace("#", "\\#"))
            lines.append("  \\node[font=\\small] at (%.4f, %.4f) {%s};"
                         "  %% TITLE" % (_mid, _bot, _safe))
    # v1.15.0 A1 复核：digital_seq 页顶留白 ≥0.3cm（standalone 边框 0.2cm）。
    # 用零墨迹 \path 把画面 bbox 上抬 0.11 格；不改任何判据、不增可见墨迹。
    if drawing.get("layout_kind") == "digital_seq":
        _wys = [q[1] for _pts, _n, _o in drawing.get("wires") or []
                for q in _pts]
        _wxs = [q[0] for _pts, _n, _o in drawing.get("wires") or []
                for q in _pts]
        if _wys:
            _py = min(_wys) - 0.13
            _px = min(_wxs)
            lines.append("  \\path %s -- %s;"
                         % (PT((_px, _py)), PT((_px + 0.002, _py))))
    lines.append("\\end{circuitikz}}")
    lines.append("\\end{document}")
    _assert_no_degenerate_draws(lines)
    return "\n".join(lines) + "\n"


# v1.14.0 S5.2b（lead 判据）：零长引线在发射端直接报错，不许静默丢弃。
# 退化段会被 oracle 的 1pt 容差当成"任意共线点都落在段上"，把两个网并成
# 一个分量（G1 Q1.C/E 假短的来源）。0.05pt ≈ 0.00176cm。
_ZERO_DRAW_PT = 0.05
_PT_PER_CM = 72.27 / 2.54
_DRAW_PAIR = re.compile(r"\(\s*(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)\s*\)")


def _assert_wire_runs_orthogonal(runs):
    """导线折线的每一段必须水平或竖直；斜段 → raise（点名 net/owner/坐标）。

    S5.3b（lead）：G26 的 net3 出现 `(164.43,168.72)→(138.92,130.45)` 斜线，
    布局阶段没能保证（_finalize_block_anchors 吸附单个端点造成）。发射端
    兜底，任何非轴段都是编译错误，不许靠布局阶段"应该不会"。
    """
    for pts, net, owner in runs:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) > 1e-6 and abs(a[1] - b[1]) > 1e-6:
                raise ValueError(
                    "非轴对齐导线段（net %s / %s）：(%.4f,%.4f)→(%.4f,%.4f)"
                    % (net, owner, a[0], a[1], b[0], b[1]))


def _assert_no_degenerate_draws(lines):
    """逐条 `\\draw` 扫相邻坐标对；距离 < 0.05pt → raise（不静默）。"""
    for line in lines:
        if "\\draw" not in line or "circle" in line:
            continue
        pts = [tuple(map(float, m.groups()))
               for m in _DRAW_PAIR.finditer(line)]
        for a, b in zip(pts, pts[1:]):
            if math.hypot(a[0] - b[0], a[1] - b[1]) * _PT_PER_CM < _ZERO_DRAW_PT:
                raise ValueError("零长引线（<%.2fpt）：%s" % (_ZERO_DRAW_PT, line.strip()))


# ---------------------------------------------------------------------------
# parity 解析：从发射产物读回标签（owner/kind/anchor/位置）——门不信任
# 计划回读，直接对账 .tex。
# v1.7.8：稠密图（8pt）的标签节点带 font=\fontsize，旧正则不认 → 8pt 图
# 的 B20L 全部漏解析（G15/G19/G20 的 label-pair-split 假 0 即此）。
# 补 font 可选组；rotate/font 顺序按发射序（rotate 在前）。
# ---------------------------------------------------------------------------
_B20L = re.compile(
    r"\\node\[anchor=center(?:,\s*rotate=([\d.]+))?(?:,\s*font=[^\]]+)?\] "
    r"at \(([-\d.]+), ([-\d.]+)\) "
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
    # F-2/F-4：块内字形也进 labels（BLOCK 名 / Sum 的 Σ 与 ±），供块族契约验。
    for m in re.finditer(
            r"\\node\[rectangle, draw[^\]]*\]\s*\((\w+)\)\s*at\s*"
            r"\(([-\d.]+), ([-\d.]+)\)\s*\{(.*?)\};", tex):
        owner, tx, ty, text = m.groups()
        if not str(text).strip():
            continue
        out.append({"owner": owner, "kind": "name", "anchor": "center",
                    "rotate": 0.0, "pos": (float(tx) + x0, y0 - float(ty)),
                    "text": text})
    _last_sum = None
    for line in tex.splitlines():
        m = re.search(r"\\node\[circle, draw[^\]]*\]\s*\((\w+)\)\s*at\s*"
                      r"\(([-\d.]+), ([-\d.]+)\)\s*\{\$\\Sigma", line)
        if m:
            owner, tx, ty = m.groups()
            _last_sum = owner
            out.append({"owner": owner, "kind": "sum", "anchor": "center",
                        "rotate": 0.0,
                        "pos": (float(tx) + x0, y0 - float(ty)),
                        "text": "$\\Sigma$"})
            continue
        m = re.search(r"\\node at \(([-\d.]+), ([-\d.]+)\)\s*\{\$([+-])\$\};",
                      line)
        if m and _last_sum:
            tx, ty, ch = m.groups()
            out.append({"owner": _last_sum, "kind": "sign",
                        "anchor": "center", "rotate": 0.0,
                        "pos": (float(tx) + x0, y0 - float(ty)),
                        "text": "$%s$" % ch})
    return out


def emit_from_geom_json(geom_path, spec=None):
    """从 geom.json 文件生成 TikZ。"""
    with open(geom_path, "r", encoding="utf-8") as f:
        geom = json.load(f)
    return emit_tikz(geom, spec)
