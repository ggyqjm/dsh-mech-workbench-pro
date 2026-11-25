#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B16 器件边（device-edge）模型：摆放与布线的单一真相源。

任务书 §4 四条硬规则（本模块是它们唯一的实现处）：
  1. 2 端元件本体只由 (a, b) 两节点决定：本体定长 BODY_LEN=1.0 格、居中放在
     两节点连线段的中点上，**不存在第二次挪动**（_nudge_symbols 已废除）。
  2. 引脚 = 本体轮廓短边的中点，由 body + orient 唯一决定；导线端点必须
     **等于**引脚坐标，不是"接近"。
  3. 空间不够时改网格（加列/换行），整张图重算；绝不把本体挪离导线。
  4. 三端器件占 2×2 格块，B/C/E（G/D/S）端子落在块边界的格点上；导线从
     端子向外正交引出，禁止直连符号中心（v1.6 斜线的根源）。

格点模型（lattice）：
  * 网络节点落在整数格点上；本体占用一条轴线段（长 1.0，居中）；
  * 全部走线 = 半格步长的正交线段；不同网络不允许穿过同一格点
    （4 字交叉在格点模型下不存在，R10/R11 由构造保证）；
  * 结点圆点由"格点上分支数 ≥ 3"决定；二度拐角没有点；
  * embed() 返回前跑 _verify()，任何不变量被破坏直接报错，不交半成品。

坐标系：行号 row 向下增大（ROW_RAIL=0 在顶），draw() 输出数据坐标
y = -row（matplotlib y 向上）。
"""

import math
import os
import sys
from collections import deque

import schematic_symbols as sym     # v1.13.0 S1：端子表真源（SymbolSpec.pins）

BODY_LEN = 1.0                      # 2 端元件本体定长（格）
DEFAULT_THICK = 0.35
ROW_RAIL, ROW_C, ROW_B, ROW_E, ROW_GND = 0, 1, 2, 3, 4

# v1.8.6：自带固定引脚的块级符号（4/5 脚）。它们的端子落点由字形 pins 决定，
# 不走矩形周边等分槽位；布局与落墨走 blocks 通道（与 Q/U 同级）。
# v1.13.0 S1：名单移到符号注册表，布局器与几何门读同一份。
GLYPH_BLOCK_KINDS = sym.GLYPH_BLOCK_KINDS
ASPECT_MIN = 9.0 / 8.0              # 宽/高下限（§4.6：宽 9cm、高 8cm 上限）
EPS = 1e-6


class EmbedError(Exception):
    """布局失败（空间不足/拓扑放不下）。调用方转成 V2Error。"""

    def __init__(self, message, code="too_dense", patch=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.patch = patch or {}


def _k(p):
    """半格精度点键。"""
    return (int(round(p[0] * 2)), int(round(p[1] * 2)))


def _eq(p, q):
    return abs(p[0] - q[0]) < EPS and abs(p[1] - q[1]) < EPS


def _half(v):
    """最近半格（0.5 倍数）。引脚锚点可落在 .35/.65 等位置，节点必须回半格。"""
    return round(float(v) * 2.0) / 2.0


# S5.3：方框/门级/IC 族不走模拟干道（S6 另有渲染器）。
NON_ANALOG_TYPES = frozenset((
    "BLOCK", "SUM", "BUS", "IC", "DFF", "JKFF", "TFF", "DLATCH", "RS",
    "COUNTER", "MUX", "MEM", "RAM", "DEC", "ENC", "HA", "FA", "SRG",
    "NOT", "AND", "OR", "NAND", "NOR", "XOR", "XNOR", "BUFFER", "TRI",
    "SCHMITT"))


def is_analog_family(elements):
    kinds = {str(e.get("type") or "").upper() for e in elements}
    return not (kinds & NON_ANALOG_TYPES)


def _norm_point(p):
    return (float(p[0]), float(p[1]))


class _Board:
    """格点/格边占用登记。值 = (net, tag)；net 允许 tuple（多网共享，如本体端点）。"""

    def __init__(self):
        self.point = {}
        self.edge = {}
        self.bodies = []    # {"rect","owner"}
        self.glyphs = []    # 块等近似包络
        self.inner = {}     # 块内部点 -> 块名（任何走线不得穿）
        self.outline = {}   # 块描边周界点 -> 块名（B21-4：回线不得贴块框跑）
        self.power_nets = set()

    def claim_point(self, p, net, tag):
        k = _k(p)
        held = self.point.get(k)
        if held is not None and not _net_ok(held[0], net):
            return False
        if held is None:
            self.point[k] = (net, tag)
        return True

    def claim_edge(self, p1, p2, net, tag):
        e = frozenset((_k(p1), _k(p2)))
        held = self.edge.get(e)
        if held is not None and not _net_ok(held[0], net):
            return False
        self.edge[e] = (net, tag)
        return self.claim_point(p1, net, tag) and self.claim_point(p2, net, tag)

    def owner(self, p):
        return self.point.get(_k(p))

    def rect_free(self, rect, owner):
        x0, y0, x1, y1 = rect
        for other in self.bodies + self.glyphs:
            if other["owner"] == owner:
                continue
            a, b, c, d = other["rect"]
            if min(x1, c) - max(x0, a) > 1e-9 and min(y1, d) - max(y0, b) > 1e-9:
                return False
        return True

    def point_in_foreign_body(self, p, net):
        px, py = p
        for body in self.bodies:
            nets = body["nets"]
            if net in nets if isinstance(nets, tuple) else net == nets:
                continue
            x0, y0, x1, y1 = body["rect"]
            if x0 + 1e-6 < px < x1 - 1e-6 and y0 + 1e-6 < py < y1 - 1e-6:
                return True
        return False

    def block_body(self, rect, axis, nets):
        """本体轴覆盖的半格边/内部半格点登记为本体占用。
        用哨兵网名，**任何走线（包括本体自己的网络）都不得沿本体穿过**；
        引脚点单独登记（见 _register），引线只允许碰到引脚为止。"""
        sentinel = ("__BODY__",) + tuple(nets)
        x0, y0, x1, y1 = rect
        if axis == "v":
            steps = int(round((y1 - y0) * 2))
            for idx in range(steps):
                a = (x0, y0 + idx * 0.5)
                b = (x0, y0 + (idx + 1) * 0.5)
                self.edge[frozenset((_k(a), _k(b)))] = (sentinel, "body")
            for idx in range(1, steps):
                p = (x0, y0 + idx * 0.5)
                self.point.setdefault(_k(p), (sentinel, "body"))
        else:
            steps = int(round((x1 - x0) * 2))
            for idx in range(steps):
                a = (x0 + idx * 0.5, y0)
                b = (x0 + (idx + 1) * 0.5, y0)
                self.edge[frozenset((_k(a), _k(b)))] = (sentinel, "body")
            for idx in range(1, steps):
                p = (x0 + idx * 0.5, y0)
                self.point.setdefault(_k(p), (sentinel, "body"))

    def block_glyph(self, rect, name):
        """内部禁区（key ×2；passable 查 _k ×1e5 — 尺度不匹配 → inner 不生效。
        这是已知折中：修复需 BFS 网格覆盖绕块通道，见 B17 §3。"""
        x0, y0, x1, y1 = rect
        xi0, xi1 = int(round(x0 * 2)), int(round(x1 * 2))
        yi0, yi1 = int(round(y0 * 2)), int(round(y1 * 2))
        for xi in range(xi0, xi1 + 1):
            for yi in range(yi0, yi1 + 1):
                self.inner[(xi, yi)] = name

    def block_outline(self, rect, name):
        """块描边周界（0.5 步长）→ 走线禁区（B21-4）。

        回线若沿块矩形边跑，会与渲染出的块框笔画重合/共享端点，被 oracle
        当成同一网络（F3 分量 5<6 的来源）。端子点由调用方 pop 出禁区
        （端子必须仍可作为引线终点/起点）。
        """
        x0, y0, x1, y1 = rect
        nx = int(round((x1 - x0) * 2))
        ny = int(round((y1 - y0) * 2))
        for idx in range(nx + 1):
            self.outline[_k((x0 + idx * 0.5, y0))] = name
            self.outline[_k((x0 + idx * 0.5, y1))] = name
        for idx in range(ny + 1):
            self.outline[_k((x0, y0 + idx * 0.5))] = name
            self.outline[_k((x1, y0 + idx * 0.5))] = name


def _net_ok(held, net):
    if held == net:
        return True
    # S5.3：网名在网表（int 3）与侧车/分组（str "3"）之间会混用；按字符串
    # 归一后再判同网，避免"自己的占用被当异网"（走线占用冲突假红）。
    if str(held) == str(net):
        return True
    if isinstance(held, tuple) and held and held[0] == "__BODY__":
        return False  # 本体哨兵：任何走线（含自身网络）不得沿本体穿过
    if isinstance(held, tuple) and net in held:
        return True
    if isinstance(held, tuple) and any(str(x) == str(net) for x in held):
        return True
    if isinstance(net, tuple) and held in net:
        return True
    if isinstance(net, tuple) and any(str(x) == str(held) for x in net):
        return True
    return False


# ---------------------------------------------------------------------------
# 通用嵌入
# ---------------------------------------------------------------------------
def embed(elements, spec, pitch=1.0, bridge_style="ladder"):
    """嵌入布局。

    pitch: 三端块 C/E 端子列距（格）。1 = 现状（matplotlib 路线冻结）；
    2 = circuitikz 路线的排版级标签格距（修补令 P1-1）。
    bridge_style: "ladder" = 现状桥式；"diamond" = 菱形桥式模板
    （修补令 P0-3，circuitikz 路线专用）。
    """
    import schematic_v2 as v2

    nodes = v2.node_set(elements)
    ground = v2._ground_node(spec, elements, nodes)
    supply = v2._supply_node(spec, elements, nodes, ground)
    degree = v2.degrees(elements)

    bridge = _detect_bridge(elements, supply, ground)
    if bridge:
        if bridge_style == "diamond":
            return _embed_bridge_diamond(elements, spec, ground, supply,
                                         degree, nodes, bridge)
        return _embed_core(elements, spec, ground, supply, degree, nodes,
                           bridge=bridge)

    # v1.9.0 D1（任务书 §3/§4）：纯门电路（基础门 + Port）走国标门级图
    # 专用嵌入——分级布局 + 确定性正交走线，与模拟通道彻底分道。
    _gates, _gports = _gate_split(elements)
    if _gates is not None:
        return _embed_digital_gates(_gates, _gports, spec)

    st = _State(elements, spec, ground, supply, degree, nodes, pitch=pitch)
    st.classify()
    st.rank_columns()
    st.place_blocks()
    st.place_two_term()
    st.assign_opens()
    st.route_all()
    drawing = st.finish()
    _band = (pitch >= 2.0
             and str(spec.get("engine") or "").lower() == "v2"
             and is_analog_family(elements))
    if pitch < 2.0:
        # 行距 2 的排版基准下宽高比天然达标；且 _aspect_widen 的
        # "A 端位移"约定会把 mark 右侧的引线从引脚上扯开（已知病），
        # circuitikz 路线直接不走它。
        _aspect_widen(drawing)
    elif not _band:
        # v1.7.3 Z4：circuitikz 路线也做列补齐——门是终像长宽比 ≤1.6，但
        # 图元外接框不含标签外扩（标签只加在页面上），实测页面比例会比图元
        # 比例差 5%~10%，故按 1/1.4 收紧留余量。_aspect_widen 只在器件间
        # 空隙插入空列、本体不定形，且 wp() 会把导线端点吸附到平移后的引脚。
        # S5.3：模拟族干道布线已定型，插列会把干道切点与支路分离（斜段/断网）；
        # 宽高比留给页级处理，不再事后插列。
        _aspect_widen(drawing, 1.0 / 1.4)
    _verify(drawing)
    # v1.8.3 R1（G19）：按图插空列/空行（间距杠杆）。必须在 _verify 之后——
    # _verify 要求本体定长 1.0 格；插线只平移整件，不拉伸本体。
    if not _band:
        _insert_lines(drawing, spec.get("column_inserts"), 0)
        _insert_lines(drawing, spec.get("row_inserts"), 1)
    # S5.2：端子钉回字形锚点（运放由端子反推中心；Q/M/J 由中心重算端子）
    _finalize_block_anchors(drawing)
    # v1.13.0 EDA S1：端口/riser 在布局定型之后补（否则改变宽高比与插列）。
    # 只给 v2 出版通道（42 金标准 / schematic.py CLI）加——符号夹具
    # （P1/symbol_spec/tikz 几何变异）测的是"符号本身"，加电源端口会改变
    # 页面尺度与标定点，属夹具口径，不该被出版装饰污染。
    if str(spec.get("engine") or "").lower() == "v2":
        _add_power_ports(drawing)
    # v1.14.0 S3：逐引脚布线会把共享干道重复登记；同网重复段去重，
    # 让每网墨迹的边缘数不再被重复边虚增（I3）。
    _canonicalize_wires(drawing)
    return drawing


# ---------------------------------------------------------------------------
# v1.9.0 D1：国标数字门级图（A1 门几何 + A2 分级布局）
#
# 任务书硬规格（§3/§4）：门体矩形 1.0×0.7 格（NOT/BUFFER 0.5×0.7）；边框即
# 门体（外面不许再套布局框）；运算符居中门体内；两输入在左边界中线 ±0.15
# 格、输出在右边界中线，引线总长 0.5 格（反相泡 d=0.12 格算进引线前段），
# 端点落在门体边界上；位号在门上沿外侧 0.15 格；level(g)=1+max(level(输入))、
# 同层纵排行距 2 格、列距 3 格（门宽 1.0 + 输出引线 0.5 + 走线 1.5）；跨度
# = 3·最大层级 − 0.5 格（全加器 8.0）。走线只许水平/竖直，确定性正交折线：
# 层间干道槽位制（每条层间网独占一列，杜绝平行重叠），端点行拍进干道产生
# 结点分叉（junction_dots ≥3 口径自动出黑点），穿越门体的横移经自由行让位。
# ---------------------------------------------------------------------------
DIGITAL_GATES = frozenset(("AND", "NAND", "OR", "NOR", "XOR", "XNOR",
                           "NOT", "BUFFER"))
GATE_BUBBLE_TYPES = frozenset(("NAND", "NOR", "XNOR", "NOT"))
GATE_BODY_H = 0.7
GATE_BODY_W = 1.0
GATE_BODY_W_SMALL = 0.5            # NOT/BUFFER 体宽
GATE_COL_PITCH = 3.0               # 门宽 1.0 + 输出引线 0.5 + 走线 1.5
GATE_ROW_PITCH = 2.0
GATE_LEAD = 0.5                    # 引脚引线总长（格，泡算在内）
GATE_IN_OFF = 0.15                 # 两输入偏离左边界中线
GATE_BUBBLE_D = 0.12               # 反相泡直径（格）
GATE_FIRST_X = 0.5                 # level-1 门左边界（端口列 0 + 引线 0.5）
GATE_Y0 = 3.0                      # 首行（engine y 向下；无轨，框由内容撑出）
# 端口走廊（0~0.5）干道槽位（绝对 x）。v1.10.0 T8：ANSI 输入脚间距
# 0.42 格（5u/20u）使首层多行网的干道需求涨到 4~5 条，原 3 槽会响亮报错。
GATE_CORRIDOR_SLOTS = (0.06, 0.12, 0.18, 0.24, 0.30, 0.36, 0.42, 0.48)
GATE_GAP_SLOTS = (0.25, 0.50, 0.75)        # 层间隙（宽 1.0）干道槽位（比例）


def _gate_split(elements):
    """纯门电路判定：非 Port/GROUND 元件全是基础门 → (gates, ports)。"""
    gate_list, port_list = [], []
    for e in elements:
        t = str(e.get("type") or "").upper()
        if t in ("PORT", "GROUND"):
            port_list.append(e)
        elif t in DIGITAL_GATES:
            gate_list.append(e)
        else:
            return None, None
    return (gate_list, port_list) if gate_list else (None, None)


def _embed_digital_gates(gates, ports, spec):
    """国标门级图专用嵌入（v1.9.0 A1/A2）。见段注释。"""
    # ---- 1. 引脚规范化与网表整理 ----
    ginfo = {}
    order = []
    for g in gates:
        name = str(g["name"])
        if name in ginfo:
            raise EmbedError("门名重复：%s" % name)
        pins = {str(k): str(v) for k, v in (g.get("pins") or {}).items()}
        t = str(g.get("type") or "").upper()
        ins = [k for k in ("in1", "in2", "in") if k in pins]
        out = "out" if "out" in pins else ("y" if "y" in pins else None)
        if out is None or not ins or len(ins) > 2:
            raise EmbedError(
                "门 %s（%s）需要 1~2 个输入脚（in1/in2 或 in）+ 1 个输出脚"
                "（out），收到 in=%s out=%s" % (name, t, ins, out))
        # v1.10.0 T8：门体尺寸/引脚落位由皮肤表给（ANSI 异形比 IEC 窄，
        # 布局间距仍是 0.5 引线 + 层间隙，只会更宽松）。
        import gate_skins
        geo = gate_skins.geometry(spec.get("gate_style"), t)
        # slot_w 保持 IEC 时代的列宽（1.0 / 0.5）——只用于列间距，避免异形
        # 变窄后整图列坐标平移（会触发布线器的"自由行不足"，实测 FA）。
        ginfo[name] = {"type": t, "pins": pins, "inputs": ins, "out": out,
                       "w": geo["w"], "h": geo["h"], "geo": geo,
                       "slot_w": (0.6 if (t in ("NOT", "BUFFER")
                                          and gate_skins.normalize_skin(
                                              spec.get("gate_style")) == "ansi")
                                  else (GATE_BODY_W_SMALL
                                        if t in ("NOT", "BUFFER")
                                        else GATE_BODY_W)),
                       "elem": g}
        order.append(name)

    net_driver = {}        # node -> ("gate", gname) | ("port", pname)
    net_loads = {}         # node -> [(gname, pin)]
    port_items = []
    for name in order:
        out_node = ginfo[name]["pins"][ginfo[name]["out"]]
        prev = net_driver.get(out_node)
        if prev is not None:
            raise EmbedError(
                "节点 %s 被两个门输出驱动（%s、%s）——门输出不许并联"
                % (out_node, prev[1], name))
        net_driver[out_node] = ("gate", name)
    for p in ports:
        pnodes = [str(v) for v in (p.get("nodes") or [])]
        if len(pnodes) != 1:
            raise EmbedError("端口 %s 必须恰 1 个节点，收到 %r"
                             % (p.get("name"), pnodes))
        port_items.append((str(p.get("name") or ""), pnodes[0]))
    in_port_of = {}
    for pname, node in port_items:
        if node in net_driver:
            continue                      # 门输出网上的端口 = 输出端口
        if node in in_port_of:
            raise EmbedError("节点 %s 挂了两个输入端口（%s、%s）"
                             % (node, in_port_of[node], pname))
        in_port_of[node] = pname
        net_driver[node] = ("port", pname)
    for name in order:
        for pin in ginfo[name]["inputs"]:
            net_loads.setdefault(ginfo[name]["pins"][pin], []).append((name, pin))
    for node, loads in sorted(net_loads.items()):
        if node not in net_driver:
            raise EmbedError(
                "节点 %s（%s 的输入）无驱动——既无门输出也无输入端口"
                % (node, "、".join("%s.%s" % gl for gl in loads)))

    # ---- 2. 分级（level = 1 + max(level(输入源))，端口 = 0）----
    level = {}
    for _round in range(len(order) + 1):
        changed = False
        for name in order:
            if name in level:
                continue
            src_lv = 0
            ready = True
            for pin in ginfo[name]["inputs"]:
                drv = net_driver.get(ginfo[name]["pins"][pin])
                if drv is None:
                    ready = False
                    break
                if drv[0] == "gate":
                    lv = level.get(drv[1])
                    if lv is None:
                        ready = False
                        break
                    src_lv = max(src_lv, lv)
            if ready:
                level[name] = 1 + src_lv
                changed = True
        if not changed:
            break
    missing = [n for n in order if n not in level]
    if missing:
        raise EmbedError(
            "这些门无法分级（反馈环或输入无驱动）：%s——门级图分级布局"
            "不支持反馈环" % "、".join(missing))
    lmax = max(level.values())

    # ---- 2.5 列（v1.11.0 S3 教材口径：同功能门同列、列内按依赖叠放）----
    # 用户裁决（§7/§8）：教材 FA 是"左列 X₁/X₂、中列 A₁/A₂、右列 O₁"。
    # 列 = 门功能族（XOR/AND/OR），族间按数据依赖拓扑排序；族内按
    # "同族前驱已落位"的顺序纵向叠放（X1 在 X2 上、A1 在 A2 上）。
    # 只有一族（如全 NAND 半加器）时回退级列——同型链必须占多列。
    def _family(n):
        t = ginfo[n]["type"].upper()
        if t in ("XOR", "XNOR"):
            return "xor"
        if t in ("AND", "NAND"):
            return "and"
        if t in ("OR", "NOR"):
            return "or"
        if t in ("NOT", "BUFFER"):
            return "not"
        return t

    fam_of = {n: _family(n) for n in order}
    fams = []
    for n in order:
        if fam_of[n] not in fams:
            fams.append(fam_of[n])
    fam_edges = set()
    for node, loads in net_loads.items():
        drv = net_driver.get(node)
        if not drv or drv[0] != "gate":
            continue
        for g, _p in loads:
            if fam_of[drv[1]] != fam_of[g]:
                fam_edges.add((fam_of[drv[1]], fam_of[g]))

    def _topo_families():
        indeg = {f: 0 for f in fams}
        for _a, _b in fam_edges:
            indeg[_b] += 1
        q = [f for f in fams if indeg[f] == 0]
        seq = []
        while q:
            f = q.pop(0)
            seq.append(f)
            for a, b in sorted(fam_edges):
                if a == f:
                    indeg[b] -= 1
                    if indeg[b] == 0:
                        q.append(b)
        return seq

    _gseq = _topo_families()
    _fam_count = {f: sum(1 for n in order if fam_of[n] == f) for f in fams}
    # v1.11.0 S3：教材"同功能门同列"只在一族有 ≥2 个门时成立（全加器的
    # X1/X2、A1/A2，表决器的 3×AND/2×OR）。全是单门时（半加器 XOR+AND）
    # 退回级列：两门同层叠放才是教材画法，否则同一行两个输出会在右端
    # 撞成一条线（S/C 标签重叠，实测）。
    if (len(_gseq) == len(fams) and len(fams) >= 2
            and any(c >= 2 for c in _fam_count.values())):
        col = {n: _gseq.index(fam_of[n]) + 1 for n in order}
    else:
        col = dict(level)
    ncols = max(col.values())

    # ---- 3. 行（列内：同族前驱落位后再排；同列行距 2 格、竖直居中）----
    row_y = {}
    decl = {name: idx for idx, name in enumerate(order)}
    by_col = {}
    for name in order:
        by_col.setdefault(col[name], []).append(name)

    def _bary_col(name):
        vals = []
        for pin in ginfo[name]["inputs"]:
            drv = net_driver[ginfo[name]["pins"][pin]]
            if drv[0] == "gate" and drv[1] in row_y \
                    and col[drv[1]] == col[name]:
                vals.append(row_y[drv[1]])
        return sum(vals) / len(vals) if vals else float(decl[name])

    max_rows = max(len(v) for v in by_col.values())
    for c, names in by_col.items():
        seq = []
        placed = set()
        remaining = list(names)
        while remaining:
            ready = []
            for n in remaining:
                ok = True
                for pin in ginfo[n]["inputs"]:
                    drv = net_driver[ginfo[n]["pins"][pin]]
                    if (drv[0] == "gate" and col[drv[1]] == c
                            and drv[1] not in placed):
                        ok = False
                        break
                if ok:
                    ready.append(n)
            if not ready:
                ready = [remaining[0]]
            ready.sort(key=lambda n: (_bary_col(n), decl[n]))
            seq.extend(ready)
            placed.update(ready)
            remaining = [n for n in remaining if n not in placed]
        by_col[c] = seq
        top = GATE_Y0 + GATE_ROW_PITCH * (max_rows - len(seq)) / 2.0
        for idx, name in enumerate(seq):
            row_y[name] = top + GATE_ROW_PITCH * idx

    # ---- 3.5 干道需求（按层预判：需竖直干道的网归入负载侧层间隙）----
    # 行分配已完成、列几何未定——正好用行集合预判各层间隙要几条干道，
    # 需求 >3 的间隙按需加宽（流水线网表常用；主四图需求 ≤3 零变化）。
    pin_row = {}
    for name in order:
        _geo = ginfo[name]["geo"]
        for pin in ginfo[name]["inputs"]:
            # 单入门的网表可能写 in1（几何表键是 in）：按 in 兜底
            _lp = _geo["pins"].get(pin) or _geo["pins"]["in"]
            pin_row[(name, pin)] = row_y[name] - (_geo["h"] / 2.0 - _lp[1])
    port_row = {}
    _used_port_rows = []
    port_best_load = {}
    port_driver = {}

    def _uniq_row(base, used):
        y = base
        k = 0
        while any(abs(y - u) < 1e-3 for u in used):
            k += 1
            y = base + (GATE_ROW_PITCH / 2.0 * ((k + 1) // 2)) \
                * (1.0 if k % 2 else -1.0)
        used.append(y)
        return y

    for pname, node in port_items:
        if node in net_driver and net_driver[node][0] == "gate":
            port_driver[pname] = net_driver[node][1]
            port_row[pname] = row_y[net_driver[node][1]]
        else:
            loads = net_loads.get(node) or []
            if not loads:
                raise EmbedError(
                    "端口 %s 挂在空网上（没连任何门脚）——门级图端口必须"
                    "接到门输入或门输出" % pname)
            best = min(loads, key=lambda gl: (row_y[gl[0]],
                                              0 if gl[1] == "in1" else 1))
            port_best_load[pname] = best
            port_row[pname] = _uniq_row(pin_row[best],
                                        _used_port_rows)
    # ---- 3.6 引脚行净距（v1.11.0 S11，terminal-first）----
    # 门体高 0.7 + 输入偏移 0.175 + 布线障碍外扩 0.5 = 1.025；当同层/邻列
    # 门中心距恰好 1.0 时，下方门的输入行离上方门体只有 0.475 格。Hanan
    # 网格只在障碍边界（+0.5）上可走，于是会在"边界行"与"引脚行"之间补
    # 一级 0.025 格台阶（NAND_HA 的 B 干线 0.2mm 错位）。
    # 处置：把受影响的门整体平移 ≤0.05 格，让引脚行落在 ≥0.5 净距上；
    # 只考虑**在它左侧列**的门体（输入走线从左侧干线过来）。必须放在
    # 干道需求计算之前——否则 blocked_rows 变化会多要车道导致槽位不足。
    _row_shift = {n: 0.0 for n in order}
    for _pass in range(2):
        moved = False
        for name in order:
            down = up = 0.0
            _hB = ginfo[name]["h"]
            for pin in ginfo[name]["inputs"]:
                _lp = (ginfo[name]["geo"]["pins"].get(pin)
                       or ginfo[name]["geo"]["pins"]["in"])
                y = row_y[name] - (_hB / 2.0 - _lp[1])
                for other in order:
                    if other == name or col[other] >= col[name]:
                        continue
                    _hA = ginfo[other]["h"]
                    top = row_y[other] - _hA / 2.0
                    bot = row_y[other] + _hA / 2.0
                    below = y - bot
                    above = top - y
                    if 0 < below < 0.5 - 1e-9:
                        down = max(down, 0.5 - below)
                    if 0 < above < 0.5 - 1e-9:
                        up = max(up, 0.5 - above)
            if down and up:
                delta = down if down <= up else -up
            elif down:
                delta = down
            elif up:
                delta = -up
            else:
                continue
            if abs(delta) < 1e-9 or abs(delta) > 0.05:
                continue
            row_y[name] += delta
            _row_shift[name] += delta
            for pin in ginfo[name]["inputs"]:
                _lp = (ginfo[name]["geo"]["pins"].get(pin)
                       or ginfo[name]["geo"]["pins"]["in"])
                pin_row[(name, pin)] = row_y[name] - (_hB / 2.0 - _lp[1])
            for p, (g, _pin) in port_best_load.items():
                if g == name:
                    port_row[p] += delta
            for p, g in port_driver.items():
                if g == name:
                    port_row[p] += delta
            moved = True
        if not moved:
            break

    demand = {}
    bridge_demand = [0]          # 走廊桥接干道预留（见下方 demand 循环）
    for node, loads in net_loads.items():
        rows = set(pin_row[(g, p)] for g, p in loads)
        drv = net_driver.get(node)
        if drv and drv[0] == "gate":
            rows.add(row_y[drv[1]])
        for pname, node2 in port_items:
            if node2 == node:
                rows.add(port_row[pname])
        if len(rows) < 2:
            continue                     # 单行网：横线直连，无干道
        load_cols = [col[g] for g, _p in loads]
        if not load_cols:
            continue                     # 无门负载（纯端口网）：不布线
        # v1.11.0 S3：同列网（如 X1→X2）不走层间干道，单独用列侧 U 形桥，
        # 不占走廊/层间隙车道。
        if drv and drv[0] == "gate" and all(c2 == col[drv[1]] for c2 in load_cols):
            continue
        k = max(load_cols) - 1
        demand[k] = demand.get(k, 0) + 1
        if k >= 1 and len(rows) >= 2:
            # 这类网若某行被门体挡住，布线器会在走廊再取一条桥接干道
            # （下方 x_c = _alloc_slot(0)）——走廊车道数必须预留。
            bridge_demand[0] += 1

    # ---- 4. 门体几何（列距 3 格基准 + 需求加宽；端子=边界点；引线总长
    # 0.5 含泡）----
    # v1.10.1 M2 干道车道制（借 xschem / logisim-evolution 的网格纪律）：
    # 每条平行干线独占一条 0.5 格车道，异网净距恒 ≥0.5 格。
    # 旧实现走廊槽位是 0.06/0.12/…/0.48（间距 0.06 格 = 0.84mm），
    # 比结点半径 0.078 格还小 —— 两条不同的网在视觉上糊成一根。
    lane_pitch = 0.5
    n_corr = max(1, demand.get(0, 0) + bridge_demand[0])
    corridor_w = lane_pitch * n_corr + 0.5          # 末车道 + 0.5 边距
    # 层间隙：d 条干道从 0.25 起、每条 0.5 一格排开（0.25/0.75/1.25…）——
    # d=2 只需 1.0 宽就满足 ≥0.5 净距；与旧的 1.0 基准取大（引线净距不缩）。
    gap_w = {k: max(1.0, lane_pitch * max(1, demand.get(k, 0)))
             for k in range(1, ncols + 1)}
    x_by_col = {1: corridor_w}
    for k in range(1, ncols + 1):
        max_w = max((ginfo[n]["slot_w"] for n in order if col[n] == k),
                    default=GATE_BODY_W)
        x_by_col[k + 1] = x_by_col[k] + max_w + GATE_LEAD + gap_w[k] \
            + GATE_LEAD
    rect_of = {}
    ink_rect_of = {}     # v1.11.0 S3：实际画出的门体（皮肤），布线障碍用
    term_of = {}
    lead_end_of = {}
    for name in order:
        t = ginfo[name]["type"]
        geo = ginfo[name]["geo"]
        w = ginfo[name]["w"]
        h = ginfo[name]["h"]
        x0 = x_by_col[col[name]]
        cy = row_y[name]
        # 占位 rect 保持 IEC 槽宽/槽高（1.0/0.5 × 0.7）：布线器与侧写都按
        # 槽位工作；异形只改**墨迹**与**端子落位**，槽宽不变（更宽松）。
        rect_of[name] = (x0, cy - GATE_BODY_H / 2.0, x0 + ginfo[name]["slot_w"],
                         cy + GATE_BODY_H / 2.0)
        sy0 = cy - h / 2.0          # 门体（皮肤）左上角：垂直居中于槽
        # 实际墨迹盒（含反相泡）：布线障碍必须用它——ANSI 门体比槽位窄
        # （0.84 vs 1.0），拿槽位当障碍会把输出端子/引脚包进障碍里。
        _ix1 = x0 + w
        if geo["bubble"]:
            _bx, _by, _br = geo["bubble"]
            _ix1 = max(_ix1, x0 + _bx + _br)
        ink_rect_of[name] = (x0, sy0, _ix1, sy0 + h)
        terms = {}
        leads = {}
        # 输入端子落在**槽位左边界**（= 符号引线外端）：OR/XOR 的 2u
        # 内收只影响符号墨迹，引线由发射器补画——否则布线器的"端子左侧
        # 即体外"假设被打破，让位/干道分配会连环报错（实测 HA/FA）。
        for pin in ginfo[name]["inputs"]:
            _lp = geo["pins"].get(pin) or geo["pins"]["in"]
            _dx, dy = _lp
            terms[pin] = (x0, sy0 + dy)
            leads[pin] = (x0 - GATE_LEAD, sy0 + dy)
        _odx, _ody = geo["pins"]["out"]
        terms[ginfo[name]["out"]] = (x0 + _odx, sy0 + _ody)
        leads[ginfo[name]["out"]] = (x0 + _odx + GATE_LEAD, sy0 + _ody)
        term_of[name] = terms
        lead_end_of[name] = leads

    # ---- 5. 端口（输入最左列 x=0，行=首个负载引脚行；输出最右列）----
    out_x_max = max(lead_end_of[n][ginfo[n]["out"]][0] for n in order)
    port_pos = {}
    out_port_nodes = set()

    for pname, node in port_items:
        if node in net_driver and net_driver[node][0] == "gate":
            if node in out_port_nodes:
                raise EmbedError("节点 %s 挂了两个输出端口（%s 与 %s）"
                                 % (node, "、".join(
                                     p for p, n2 in port_items if n2 == node),
                                   pname))
            out_port_nodes.add(node)
            port_pos[pname] = (out_x_max, row_y[net_driver[node][1]])
        else:
            loads = net_loads.get(node) or []
            if not loads:
                raise EmbedError(
                    "端口 %s 挂在空网上（没连任何门脚）——门级图端口必须"
                    "接到门输入或门输出" % pname)
            best = min(loads, key=lambda gl: (row_y[gl[0]],
                                              0 if gl[1] == "in1" else 1))
            port_pos[pname] = (0.0, port_row[pname])

    # ---- 6. 布线（确定性正交折线；干道槽位制 + 自由行让位）----
    nets = {}
    for name in order:
        out_node = ginfo[name]["pins"][ginfo[name]["out"]]
        nets.setdefault(out_node, []).append(
            (term_of[name][ginfo[name]["out"]][0],
             term_of[name][ginfo[name]["out"]][1], "drv", name))
        for pin in ginfo[name]["inputs"]:
            node = ginfo[name]["pins"][pin]
            tp = term_of[name][pin]
            nets.setdefault(node, []).append((tp[0], tp[1], "load",
                                              "%s.%s" % (name, pin)))
    for pname, node in port_items:
        pp = port_pos[pname]
        nets.setdefault(node, []).append((pp[0], pp[1], "port", pname))

    # 层间隙（含端口走廊 gap0）与干道槽位（按 demand 自适应）
    gap_lo = {0: 0.0}
    gap_hi = {0: corridor_w - 0.05}
    for k in range(1, ncols + 1):
        stubs = [lead_end_of[n][ginfo[n]["out"]][0]
                 for n in order if col[n] == k]
        atts = [lead_end_of[n][pin][0]
                for n in order if col[n] == k + 1
                for pin in ginfo[n]["inputs"]]
        if stubs and atts:
            gap_lo[k] = max(stubs)
            gap_hi[k] = max(stubs) + gap_w[k]
    slot_used = {}

    def _alloc_slot(k):
        idx = slot_used.get(k, 0)
        d = demand.get(k, 0)
        if k == 0:
            # v1.10.1 M2：走廊车道按 n_corr 条、间距 lane_pitch 排开
            slots = [lane_pitch * (i + 1) for i in range(n_corr)]
            if idx >= len(slots):
                raise EmbedError("端口走廊走线槽位不足（>%d 条干道）" % len(slots))
            x_t = slots[idx]
        else:
            # v1.10.1 M2：车道绝对位置 0.25 + 0.5·i（相对 gap_lo），
            # 相邻干道恒 ≥0.5 格；间隙宽度已保证末车道不贴右缘。
            slots = [0.25 + lane_pitch * i for i in range(max(1, d))]
            if idx >= len(slots):
                raise EmbedError("层间隙 %d 走线槽位不足（>%d 条干道）"
                                 % (k, len(slots)))
            x_t = gap_lo[k] + slots[idx]
        slot_used[k] = idx + 1
        return x_t

    all_rows = sorted(set(row_y.values()))
    # v1.11.0 M3/S4：自由行候选必须**完全避开所有门体带**（|y−行中心| >
    # 半高+0.05）。旧实现假设行距恒 2 格，取相邻行的 1/4、1/2、3/4 处；
    # M3 的"同层竖直居中"会让不同层的行只隔 1 格（FA 的 level1/level3），
    # 那时 1/4 处恰好落在门体内部（实测 3.25 穿 X1 体）。
    def _row_free(y):
        return all(abs(y - row_y[g]) > GATE_BODY_H / 2.0 + 0.05
                   for g in order)

    # v1.10.0 T8：自由行候选从"每段 1 条"加密到"每段 3 条"——异形门输入
    # 缩进后让位折线增多，原候选池会在全加器上耗尽（响亮报错，实测）。
    free_pool = [all_rows[0] - GATE_ROW_PITCH / 2.0]
    for _a, _b in zip(all_rows, all_rows[1:]):
        _span = _b - _a
        free_pool += [_a + _span * f for f in (0.25, 0.5, 0.75)]
    free_pool.append(all_rows[-1] + GATE_ROW_PITCH / 2.0)
    free_pool += [all_rows[0] - GATE_ROW_PITCH]
    free_pool += [all_rows[-1] + GATE_ROW_PITCH]
    # v1.11.0 S4：行上下 0.5 格也是合法自由行（门体带外、离门 0.15 格）；
    # 共享行布局下可用自由行变少（FA 的 ANSI 皮肤让位更多），补足候选池。
    for _r in all_rows:
        free_pool += [_r - GATE_ROW_PITCH / 4.0, _r + GATE_ROW_PITCH / 4.0]
    free_pool = [y for y in sorted(set(free_pool)) if _row_free(y)]
    used_free = set()
    lift_spans = {}        # 列 x -> [(ylo, yhi)]（同列让位竖线不许重叠）

    col_endpoints = {}     # 列 x -> [endpoint 行]（让位竖线的避让集）
    for node in sorted(nets):
        for p in nets[node]:
            col_endpoints.setdefault(round(p[0], 6), []).append(p[1])

    def _alloc_free_row(lift_x, py):
        blocked = sorted(set(col_endpoints.get(round(lift_x, 6), [])))
        spans = lift_spans.get(round(lift_x, 6), [])
        cands = sorted(free_pool, key=lambda y: abs(y - py))
        for y_f in cands:
            if y_f in used_free:
                continue
            ylo, yhi = min(py, y_f), max(py, y_f)
            if any(ylo < b < yhi for b in blocked):
                continue
            if any(ylo < s1 and s0 < yhi for s0, s1 in spans):
                continue
            used_free.add(y_f)
            lift_spans.setdefault(round(lift_x, 6), []).append((ylo, yhi))
            return y_f
        raise EmbedError("自由行不足：无法为 (%.2f, %.2f) 的让位竖线找到净行"
                         % (lift_x, py))

    def _row_crosses_body(y, xa, xb):
        lo_x, hi_x = min(xa, xb), max(xa, xb)
        return any(rect_of[g][0] < hi_x - 1e-9 and rect_of[g][2] > lo_x + 1e-9
                   and abs(y - row_y[g]) < GATE_BODY_H / 2.0 + 0.05
                   for g in order)

    def _row_taps(row_y_val, row_pts, x_t, node, owner):
        """一行的横移：干道两侧各一条折线（途经该行全部端点作顶点，
        端口圆因此落在墨迹上）；直连穿越门体时经自由行让位。"""
        runs = []
        left = sorted([p for p in row_pts if p[0] < x_t - 1e-9],
                      key=lambda p: p[0])
        right = sorted([p for p in row_pts if p[0] > x_t + 1e-9],
                       key=lambda p: p[0])
        for side, chain in (("L", left), ("R", right)):
            if not chain:
                continue
            chain = [(p[0], p[1]) for p in chain]     # 归一化为 (x, y)
            far = chain[0] if side == "L" else chain[-1]
            if not _row_crosses_body(row_y_val,
                                     min(far[0], x_t), max(far[0], x_t)):
                pts_chain = (chain + [(x_t, row_y_val)] if side == "L"
                             else [(x_t, row_y_val)] + chain)
                runs.append(pts_chain)
                continue
            # 让位：远端先回到引线外端列（端口列/引线外端），竖移到自由行
            far_x = far[0]
            lift_x = far_x - GATE_LEAD if far_x >= GATE_FIRST_X else far_x
            y_f = _alloc_free_row(lift_x, row_y_val)
            mid = ([p for p in chain if lift_x < p[0] < far_x]
                   if side == "L" else
                   [p for p in chain if far_x < p[0] < lift_x])
            # v1.10.0 T8：让位折线必须**显式连回远端端点**。旧代码默认
            # lift_x 就是"引线外端"（端子外 0.5），靠发射器画引线补齐；
            # ANSI 异形输入缩进 2u 后 far_x≠引线外端，缺口 1u 会让整条网
            # 与门脚断开（E4 假红，实测 HA）。
            if side == "L":
                runs.append([(far_x, row_y_val)]
                            + sorted(mid, key=lambda p: p[0])
                            + [(lift_x, row_y_val), (lift_x, y_f),
                               (x_t, y_f)])
            else:
                runs.append([(x_t, y_f), (lift_x, y_f), (lift_x, row_y_val)]
                            + sorted(mid, key=lambda p: p[0])
                            + [(far_x, row_y_val)])
        return runs

    def _route_drv_port(drv, port):
        """门输出→输出端口的 2–4 段专用走线（v1.11.0 S6）。

        直出线会贴/穿其它门体时（FA 的 S 与 A₂ 同排），改走全图外侧：
        drv → 门外 0.5 → 外侧自由行 → 端口列 → 端口。所有段离门体 ≥0.5。
        找不到净路返回 None（交回通用布线）。
        """
        def seg_ok(a, b):
            for g in order:
                r = ink_rect_of[g]
                terms = term_of.get(g, {})
                if any(max(abs(a[0] - t[0]), abs(a[1] - t[1])) <= 0.51
                       for t in terms.values()) or \
                        any(max(abs(b[0] - t[0]), abs(b[1] - t[1])) <= 0.51
                            for t in terms.values()):
                    continue
                x0 = r[0] - 0.49
                y0 = r[1] - 0.49
                x1 = r[2] + 0.49
                y1 = r[3] + 0.49
                dx, dy = b[0] - a[0], b[1] - a[1]
                t0, t1 = 0.0, 1.0
                hit = True
                for p, q in ((-dx, a[0] - x0), (dx, x1 - a[0]),
                             (-dy, a[1] - y0), (dy, y1 - a[1])):
                    if abs(p) < 1e-12:
                        if q < 0:
                            hit = False
                            break
                        continue
                    rr = q / p
                    if p < 0:
                        t0 = max(t0, rr)
                    else:
                        t1 = min(t1, rr)
                if hit and t0 <= t1:
                    return False
            return True

        dx, dy = float(drv[0]), float(drv[1])
        px, py = float(port[0]), float(port[1])
        cands = []
        if abs(dy - py) < 1e-9:
            cands.append([(dx, dy), (px, py)])
        else:
            for xv in (dx + 0.5, dx + 1.0, dx + 1.5):
                cands.append([(dx, dy), (xv, dy), (xv, py), (px, py)])
        _top = min(r[1] for r in ink_rect_of.values()) - 0.6
        _bot = max(r[3] for r in ink_rect_of.values()) + 0.6
        for yo in (_bot, _top):
            cands.append([(dx, dy), (dx + 0.5, dy), (dx + 0.5, yo),
                          (px, yo), (px, py)])
        best = None
        for run in cands:
            if not all(seg_ok(a, b) for a, b in zip(run, run[1:])):
                continue
            L = sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                    for a, b in zip(run, run[1:]))
            if best is None or L < best[0]:
                best = (L, run)
        return best[1] if best else None

    wires = []
    nodes_pos = {}
    all_terms = {n: list(pts) for n, pts in nets.items()}
    # v1.11.0 S3：同列分支（X1→X2）先摘出，走列侧 U 形桥；其余端点仍走
    # 层间干道。混合同列/跨列的网（FA 的 net5: X1→X2 + X1→A2）必须按
    # **分支**拆，不能整网判定。
    u_branches = []
    for node in sorted(list(nets)):
        drv = next((p for p in nets[node] if p[2] == "drv"), None)
        if drv is None or drv[3] not in col:
            continue
        u = [p for p in nets[node] if p[2] == "load"
             and col.get(str(p[3]).split(".")[0]) == col[drv[3]]]
        if not u:
            continue
        u_branches.append((node, drv, list(u)))
        nodes_pos.setdefault(node, (drv[0], drv[1]))
        nets[node] = [p for p in nets[node] if p not in u]
        if len(nets[node]) < 2:
            nets.pop(node, None)
    for node in sorted(nets):
        pts = []
        seen = set()
        for p in nets[node]:
            key = (round(p[0], 6), round(p[1], 6))
            if key not in seen:
                seen.add(key)
                pts.append((p[0], p[1], p[2], p[3]))
        owner = next((p[3] for p in pts if p[2] == "drv"),
                     next((p[3] for p in pts if p[2] == "port"), ""))
        nodes_pos.setdefault(node, (pts[0][0], pts[0][1]))
        ys = sorted({round(p[1], 6) for p in pts})
        xs = sorted({round(p[0], 6) for p in pts})
        _kinds = {p[2] for p in pts}
        if len(pts) == 2 and _kinds == {"drv", "port"}:
            _drv = next(p for p in pts if p[2] == "drv")
            _prt = next(p for p in pts if p[2] == "port")
            _run = _route_drv_port(_drv, _prt)
            if _run:
                wires.append((_run, node, owner))
                continue
        if len(ys) == 1 and len(xs) > 1:
            spts = sorted(pts, key=lambda p: p[0])
            for a, b in zip(spts, spts[1:]):
                if b[0] - a[0] > 1e-9:
                    wires.append(([(a[0], a[1]), (b[0], b[1])], node, owner))
            continue
        # 多行 → 竖直干道；列跨出走廊才用层间隙槽位，否则走廊槽位
        if len(xs) == 1:
            k = 0
        else:
            k = None
            lo_c, hi_c = xs[0], xs[-1]
            for kk in sorted(gap_lo):
                if kk >= 1 and gap_lo[kk] >= lo_c - 1e-9 \
                        and gap_hi[kk] <= hi_c + 1e-9:
                    k = kk
            if k is None:
                k = 0
        x_t = _alloc_slot(k)
        by_row = {}
        for p in pts:
            by_row.setdefault(round(p[1], 6), []).append(p)
        # 行分类：该行左链直连干道是否穿越门体（只有干线落在层间隙、
        # 行上有 level-1 端子/端口时才可能穿越）。
        blocked_rows = []
        for ry, row_pts in by_row.items():
            left = [p for p in row_pts if p[0] < x_t - 1e-9]
            if not left:
                continue
            far_x = min(p[0] for p in left)
            if _row_crosses_body(ry, far_x, x_t):
                blocked_rows.append(ry)
        stops = set(ys)
        tap_runs = []

        if blocked_rows:
            # 双干道 + 自由行桥接（v1.9.0）：被门体挡住的行走走廊干道
            # （端口侧），其余行走层间干道，两干道在门间自由行上桥接——
            # 消灭"绕门顶/绕门底"的回框走线。
            # v1.11.0 S4（M4 去绕远）：被挡行按**端点自身在外侧**选出口——
            # 驱动脚在门右缘、负载脚在门左缘，先水平出到门外 0.2 格，再竖
            # 直到自由行、横移到最近干道。旧实现把所有点一律往左送走廊，
            # 驱动脚（右缘）往左横穿自己门体、再横穿对侧门体（FA 的 A1→O1
            # 实测 11.15 格绕行）。
            x_c = _alloc_slot(0)
            span_lo = min(ys)
            span_hi = max(ys)

            def _pick_bridge_row():
                # 先取网行跨度内侧的自由行（桥在门与门之间走，不绕门顶/
                # 门底）；内侧没有再退回全局最近。
                inside = [y for y in free_pool
                          if span_lo < y < span_hi and y not in used_free]
                if inside:
                    return min(inside,
                               key=lambda y: min(abs(y - ry)
                                                 for ry in blocked_rows))
                out = [y for y in free_pool if y not in used_free]
                return min(out, key=lambda y: min(abs(y - ry)
                                                  for ry in blocked_rows)) \
                    if out else None

            def _h_clear(y, x0, x1):
                """水平段是否不穿任何门体（严格内部，边界可擦）。"""
                lo, hi = min(x0, x1) + 1e-6, max(x0, x1) - 1e-6
                for g in order:
                    r = rect_of[g]
                    if (lo < r[2] - 1e-6 and hi > r[0] + 1e-6
                            and r[1] + 1e-6 < y < r[3] - 1e-6):
                        return False
                return True

            y_f = _pick_bridge_row()
            if y_f is None:
                raise EmbedError("网 %s 桥接自由行不足" % node)
            used_free.add(y_f)
            gap_stops = {round(y_f, 6)}
            c_stops = set()
            # 干道偏好：网里已有端点在 x_t 右侧（如负载在下一列）时，全部
            # 端点优先并入 x_t——同一条网只走一条主干的"就近直连+x_c 绕行"
            # 会在阻塞行上多跑一整段（NAND_HA 的 A 网实测 1.9×）。
            _prefer = x_t if any(p[0] > x_t + 1e-9 for p in pts) else None
            for ry in sorted(by_row):
                row_pts = [(p[0], p[1], p[2], p[3]) for p in by_row[ry]]
                if ry in blocked_rows:
                    for (px, py, kind, own) in row_pts:
                        gname = None
                        if kind == "drv":
                            gname = own
                        elif kind == "load":
                            gname = str(own).split(".")[0]
                        r = rect_of.get(gname)
                        _cands = []
                        if _prefer is not None:
                            _cands.append(_prefer)
                        if kind == "drv":
                            _cands += [t for t in (x_t, x_c) if t > px + 1e-9]
                        elif kind == "load":
                            _cands += [t for t in (x_t, x_c) if t < px - 1e-9]
                        _cands += [x_c, x_t]
                        direct = None
                        for t in _cands:
                            if r is None and t != x_c and kind != "port":
                                continue
                            if _h_clear(ry, px, t):
                                direct = t
                                break
                        if direct is None:
                            direct = x_c if abs(px - x_c) <= abs(px - x_t) else x_t
                        if _h_clear(ry, px, direct):
                            tap_runs.append([(px, py), (direct, py)])
                        else:
                            lx = (r[2] + 0.2) if kind == "drv" else \
                                ((r[0] - 0.2) if r is not None else px)
                            if abs(lx - px) > 1e-9:
                                tap_runs.append([(px, py), (lx, py)])
                            _t2 = []
                            if _prefer is not None:
                                _t2.append(_prefer)
                            if kind == "drv":
                                _t2 += [t for t in (x_t, x_c) if t > lx + 1e-9]
                            else:
                                _t2 += [t for t in (x_t, x_c) if t < lx - 1e-9]
                            _t2 += [x_c, x_t]
                            target = min(_t2, key=lambda t: abs(t - lx))
                            tap_runs.append([(lx, py), (lx, y_f),
                                             (target, y_f)])
                            direct = target
                        _st = (c_stops if abs(direct - x_c) <= 1e-9
                               else gap_stops)
                        _st.update((round(ry, 6), round(y_f, 6)))
                    continue
                if len(row_pts) == 1 and abs(row_pts[0][0] - x_t) <= 1e-9:
                    continue
                for run in _row_taps(ry, row_pts, x_t, node, owner):
                    tap_runs.append(run)
                    # 让位折线可能以自由行收尾，必须把折线上所有 y 都登记
                    # 为干道停靠点（只记 run[-1] 会漏掉桥接行，实测 HA）
                    gap_stops.update(round(pt[1], 6) for pt in run)
            if len(c_stops) >= 2:
                sc = sorted(c_stops)
                for ya, yb in zip(sc, sc[1:]):
                    wires.append(([(x_c, ya), (x_c, yb)], node, owner))
            if len(gap_stops) >= 2:
                sg = sorted(gap_stops)
                for ya, yb in zip(sg, sg[1:]):
                    wires.append(([(x_t, ya), (x_t, yb)], node, owner))
            if len(c_stops) >= 1 and len(gap_stops) >= 1:
                tap_runs.append([(x_c, y_f), (x_t, y_f)])
        else:
            stops = set(ys)
            for ry in sorted(by_row):
                row_pts = by_row[ry]
                if len(row_pts) == 1 and abs(row_pts[0][0] - x_t) <= 1e-9:
                    continue
                for run in _row_taps(ry, row_pts, x_t, node, owner):
                    tap_runs.append(run)
                    stops.update(round(pt[1], 6) for pt in run)
            sstops = sorted(stops)
            for ya, yb in zip(sstops, sstops[1:]):
                wires.append(([(x_t, ya), (x_t, yb)], node, owner))
        wires.extend((run, node, owner) for run in tap_runs)

    # ---- 6.5 同列分支：列侧 U 形桥（教材画法 X1→X2）----
    for _idx, (node, drv, _loads) in enumerate(u_branches):
        c = col[drv[3]]
        col_lo = min(rect_of[g][0] for g in order if col[g] == c)
        col_hi = max(rect_of[g][2] for g in order if col[g] == c)
        x_r = col_hi + 0.55 + 0.5 * _idx
        x_l = col_lo - 0.55 - 0.5 * _idx
        for p in _loads:
            dy, dl = drv[1], p[1]
            lo, hi = min(dy, dl), max(dy, dl)
            mids = [y for y in free_pool if lo < y < hi]
            y_mid = (min(mids, key=lambda y: abs(y - (lo + hi) / 2.0))
                     if mids else (lo + hi) / 2.0)
            run = [(drv[0], dy), (x_r, dy), (x_r, y_mid),
                   (x_l, y_mid), (x_l, dl), (p[0], dl)]
            wires.append((run, node, drv[3]))

    # ---- 6.6 正交最短路复检（M4 去绕远，保守替换）----
    # 对每条网在 Hanan 网格上求正交最短连接树（门体为障碍），只有当新
    # 总长 < 旧总长 × 0.98 且每段都不穿门体时才替换。确定性、只缩短，
    # 保证"3 段折线可被 1–2 段替代且不撞障碍 → 替换"。
    _MARGIN = 0.5           # v1.11.0 S6：导线离门体 ≥0.5 格（wire-near-body）
    _LANE_GAP = 0.5         # 与既有异网竖直干线的净距下限（M2 车道制）

    def _obstacles():
        obs = [(r[0] - _MARGIN, r[1] - _MARGIN,
                r[2] + _MARGIN, r[3] + _MARGIN)
               for r in ink_rect_of.values()]
        # v1.11.0 S6：数字门位号钉在北侧（离体 0.35、字高约 0.35）——布线
        # 必须让开这块"标签带"，否则 U 形桥会从位号中间穿过（FA 的 X₂ 实测）。
        for g in order:
            r = rect_of[g]
            cy = (r[1] + r[3]) / 2.0
            ir = ink_rect_of[g]
            h = ir[3] - ir[1]
            cx = (r[0] + r[2]) / 2.0
            top = cy - h / 2.0
            obs.append((cx - 0.3, top - 0.75, cx + 0.3, top - 0.30))
        return obs

    _OBS = _obstacles()

    def _h_ok(y, x0, x1):
        lo, hi = min(x0, x1), max(x0, x1)
        for (a, b, c, d) in _OBS:
            if b < y < d and min(hi, c) - max(lo, a) > 1e-6:
                return False
        return True

    def _v_ok(x, y0, y1):
        lo, hi = min(y0, y1), max(y0, y1)
        for (a, b, c, d) in _OBS:
            if a < x < c and min(hi, d) - max(lo, b) > 1e-6:
                return False
        return True

    def _net_len(node):
        tot = 0.0
        for pts, n2, _o in wires:
            if n2 != node:
                continue
            tot += sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                       for a, b in zip(pts, pts[1:]))
        return tot

    def _route_net(node, terms):
        """terms: [(x, y, kind)] → (runs, len) 或 None。

        端子先沿"离开门体"方向外移 _MARGIN 作为网格起点（端子到网格
        起点是一段真实短引线），网格只在门体外扩盒**之外**建边。
        """
        raw = []
        pts = []
        for (x, y, kind) in terms:
            q = (round(float(x), 6), round(float(y), 6))
            if any(q == r for r in raw):
                continue
            raw.append(q)
            if kind == "load":
                gx = q[0] - _MARGIN
            elif kind == "drv":
                gx = q[0] + _MARGIN
            else:
                gx = q[0]
            pts.append((round(gx, 6), q[1]))
        if len(pts) < 2 or len(pts) > 4:
            return None
        xs = set()
        ys = set()
        for (x, y) in pts:
            xs.add(round(x, 6))
            ys.add(round(y, 6))
        for (a, b, c, d) in _OBS:
            xs.add(round(a, 6))
            xs.add(round(c, 6))
            ys.add(round(b, 6))
            ys.add(round(d, 6))
        xs = sorted({x for x in xs if -1e-9 <= x})
        ys = sorted(ys)

        def idx(v, arr):
            return arr.index(v)

        def key(x, y):
            return (idx(x, xs), idx(y, ys))

        import heapq
        edges = {}

        def add_edge(p1, p2):
            w = abs(p1[0] - p2[0]) + abs(p1[1] - p2[1])
            edges.setdefault(p1, []).append((p2, w))
            edges.setdefault(p2, []).append((p1, w))

        for j, y in enumerate(ys):
            for i in range(len(xs) - 1):
                if _h_ok(y, xs[i], xs[i + 1]):
                    add_edge(key(xs[i], y), key(xs[i + 1], y))
        for i, x in enumerate(xs):
            for j in range(len(ys) - 1):
                if _v_ok(x, ys[j], ys[j + 1]):
                    add_edge(key(x, ys[j]), key(x, ys[j + 1]))

        def dijkstra(sources):
            dist = {}
            prev = {}
            h = []
            for s in sources:
                dist[s] = 0.0
                heapq.heappush(h, (0.0, s))
            while h:
                w, u = heapq.heappop(h)
                if w > dist.get(u, 1e18) + 1e-12:
                    continue
                for v, ew in edges.get(u, ()):
                    nw = w + ew
                    if nw + 1e-12 < dist.get(v, 1e18):
                        dist[v] = nw
                        prev[v] = u
                        heapq.heappush(h, (nw, v))
            return dist, prev

        import itertools
        best_tree = None
        best_cost = None
        for perm in itertools.permutations(range(1, len(pts))):
            tree = {key(pts[0][0], pts[0][1])}
            tree_edges = []
            ok = True
            for ti in perm:
                t = pts[ti]
                tk = key(t[0], t[1])
                if tk in tree:
                    continue
                dist, prev = dijkstra(list(tree))
                if tk not in dist:
                    ok = False
                    break
                path = [tk]
                while path[-1] in prev:
                    path.append(prev[path[-1]])
                path.reverse()
                for u, v in zip(path, path[1:]):
                    tree.add(u)
                    tree_edges.append((u, v))
            if not ok:
                continue
            cost = sum(abs(xs[i1] - xs[i0]) + abs(ys[j1] - ys[j0])
                       for (i0, j0), (i1, j1) in tree_edges)
            if best_cost is None or cost < best_cost - 1e-9:
                best_cost = cost
                best_tree = list(tree_edges)
        if best_tree is None:
            return None
        runs = []
        for (i0, j0), (i1, j1) in best_tree:
            runs.append([(xs[i0], ys[j0]), (xs[i1], ys[j1])])
        for q, g in zip(raw, pts):
            if abs(q[0] - g[0]) > 1e-9:
                runs.append([q, g])
        total = sum(abs(b[0] - a[0]) + abs(b[1] - a[1])
                    for run in runs for a, b in zip(run, run[1:]))
        return runs, total

    def _lane_conflict(node, runs):
        """新路径的竖直段与**其他网**既有竖直段净距 <0.5 且投影重叠 → 拒绝。"""
        old = []
        for pts, n2, _o in wires:
            if n2 == node:
                continue
            for a, b in zip(pts, pts[1:]):
                if abs(a[0] - b[0]) < 1e-9:
                    old.append((str(n2), float(a[0]), a[1], b[1]))
        old_spans = _merge_spans_local(old)
        new_spans = _merge_spans_local(
            [(str(node), float(a[0]), a[1], b[1])
             for run in runs for a, b in zip(run, run[1:])
             if abs(a[0] - b[0]) < 1e-9])
        for _n, x, y0, y1 in new_spans:
            for n2, x2, ya, yb in old_spans:
                if min(y1, yb) - max(y0, ya) <= 1e-6:
                    continue
                if abs(x - x2) < _LANE_GAP - 1e-9:
                    return True
        return False

    def _merge_spans_local(items):
        by = {}
        for net, x, y0, y1 in items:
            by.setdefault((net, round(x, 6)), []).append(
                (min(y0, y1), max(y0, y1)))
        out = []
        for (net, x), spans in by.items():
            spans.sort()
            cur = list(spans[0])
            for a, b in spans[1:]:
                if a <= cur[1] + 1e-9:
                    cur[1] = max(cur[1], b)
                else:
                    out.append((net, x, cur[0], cur[1]))
                    cur = [a, b]
            out.append((net, x, cur[0], cur[1]))
        return out

    for node in sorted(all_terms):
        terms = all_terms[node]
        if len(terms) < 2:
            continue
        old = _net_len(node)
        got = _route_net(node, [(p[0], p[1], p[2]) for p in terms])
        if not got:
            continue
        new, new_len = got
        if new_len >= old * 0.98:
            continue
        if _lane_conflict(node, new):
            continue
        owner = next((p[3] for p in terms if p[2] == "drv"),
                     next((p[3] for p in terms if p[2] == "port"), ""))
        wires[:] = [(pts, n2, o) for (pts, n2, o) in wires if n2 != node]
        for run in new:
            wires.append((run, node, owner))

    # ---- 6.7 合并同网共线碎段（v1.11.0 S11）----
    # 布线器把一条干线拆成 0.05/0.15 的多段（车道停靠点/让位点），几何上
    # 是共线的，但在 SVG 里会留下亚 2pt 短段（M1 存量与 wire-step 噪声）。
    # 只在**度为 2 的共享端点**合并：T 形分叉点保留为端点，预言机的连通
    # 分量合并规则（共享端点）不受影响。
    def _rk(p):
        return (round(float(p[0]), 6), round(float(p[1]), 6))

    def _merge_collinear(segs, prot=()):
        def _interior(p, skip):
            """p 是否落在另一段同网线段的内部（T 形/十字分叉，不能合并）。"""
            for k, (a, b, _o) in enumerate(segs):
                if k in skip or _eq(p, a) or _eq(p, b):
                    continue
                cross = (b[0] - a[0]) * (p[1] - a[1]) \
                    - (b[1] - a[1]) * (p[0] - a[0])
                if abs(cross) > 1e-9:
                    continue
                if (min(a[0], b[0]) - 1e-9 <= p[0] <= max(a[0], b[0]) + 1e-9
                        and min(a[1], b[1]) - 1e-9 <= p[1]
                        <= max(a[1], b[1]) + 1e-9):
                    return True
            return False

        while True:
            inc = {}
            for idx, (a, b, _o) in enumerate(segs):
                inc.setdefault(_rk(a), []).append(idx)
                inc.setdefault(_rk(b), []).append(idx)
            hit = None
            for key, idxs in inc.items():
                if len(idxs) != 2 or key in prot:
                    continue
                i, j = idxs
                a1, b1, _o1 = segs[i]
                a2, b2, _o2 = segs[j]
                if _rk(a1) == key:
                    p, q1 = a1, b1
                elif _rk(b1) == key:
                    p, q1 = b1, a1
                else:
                    continue
                if _rk(a2) == key:
                    q2 = b2
                elif _rk(b2) == key:
                    q2 = a2
                else:
                    continue
                cross = (q1[0] - p[0]) * (q2[1] - p[1]) \
                    - (q1[1] - p[1]) * (q2[0] - p[0])
                if abs(cross) > 1e-9:
                    continue
                if _interior((key[0], key[1]), {i, j}):
                    continue        # T 形/十字分叉：保留端点与结点
                hit = (i, j, q1, q2, _o1)
                break
            if hit is None:
                break
            i, j, q1, q2, owner = hit
            segs = [s for k, s in enumerate(segs) if k not in (i, j)]
            segs.append([q1, q2, owner])
        return segs

    _by_net = {}
    # 端子/引脚点必须保留为端点（预言机按端点接引脚；合并穿过引脚会让
    # 引线变成"穿点不接"，且贴体判据的端子豁免也会失效）。
    _prot_pts = set()
    for _name in order:
        _prot_pts.update(_rk(p) for p in term_of[_name].values())
    for _pts, _net, _owner in wires:
        for _a, _b in zip(_pts, _pts[1:]):
            if not _eq(_a, _b):
                _by_net.setdefault(str(_net), []).append(
                    [tuple(_a), tuple(_b), _owner])
    wires = []
    for _net in _by_net:
        for _a, _b, _owner in _merge_collinear(_by_net[_net], _prot_pts):
            wires.append(([_a, _b], _net, _owner))

    # ---- 7. 组装 drawing（与模拟通道同构；无轨/无地/无桥）----
    blocks = []
    for name in order:
        blocks.append({
            "name": name, "kind": ginfo[name]["type"],
            "type": ginfo[name]["type"],
            "rect": rect_of[name], "terminals": term_of[name],
            "node_map": dict(ginfo[name]["pins"]),
            "nodes": [ginfo[name]["pins"][p] for p in
                      ginfo[name]["inputs"] + [ginfo[name]["out"]]],
            "params": {}, "element": ginfo[name]["elem"], "flip": False,
            # v1.11.0 M3：级号/列号随 drawing 下发（只读附加键；oracle/
            # 侧写只读已知键，加法安全），供级列判据按列分组。
            "level": level[name],
            "col": col[name],
            # v1.11.0 S11：terminal-first 净距补偿量（只读）。
            # gate-pitch-fixed 用 2.0 + Δshift 的**记录值**判，不再放宽容差。
            "row_shift": round(_row_shift.get(name, 0.0), 6),
        })
    ports_out = []
    for pname, node in port_items:
        ports_out.append({"name": pname, "node": node,
                          "pos": port_pos[pname], "ground": False, "pin": True})
    return {
        "nodes": nodes_pos, "devices": [], "blocks": blocks, "wires": wires,
        "ports": ports_out, "opens": [], "supply": None, "ground": None,
        "use_top_rail": False, "supply_row": None, "gnd_row": None,
        "supply_taps": [], "gnd_taps": [], "bridge": None,
        "layout_kind": "digital_gates",
    }


def _insert_lines(drawing, cuts, axis=0):
    """在给定 x（axis=0）或 y（axis=1）处插入空行/空列（每处 +1 格）。

    背景（v1.8.3 R1）：G19 的 R2a 右缘到 U3 运放墨迹只有 0.5 格，而 8pt
    的 `10 kΩ` 渲染盒约 1.26 格——几何不等式，单靠 label_gap 无解；
    Vin2 的标签又被下方 y=8 的结点圆夹住。插一列 + 插一行分别解决两处，
    代价各 1 格。器件/块按中心整体平移（跨切线的本体不被拉长），导线
    端点命中器件引脚/块端子时跟随其新坐标（防悬空/斜线），其余点按切线
    左右平移。
    """
    if not cuts:
        return
    if isinstance(cuts, (int, float)):
        cuts = [cuts]
    cuts = sorted(float(c) for c in cuts)

    def shift(c):
        return float(sum(1 for t in cuts if c > t + 1e-9))

    def mp(p):
        q = [p[0], p[1]]
        q[axis] += shift(q[axis])
        return tuple(q)

    pre_pins = []
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            pre_pins.append({"key": ("dev", dev["name"], idx),
                             "pos": (round(p[0], 6), round(p[1], 6))})
    for blk in drawing["blocks"]:
        for tname, p in (blk.get("terminals") or {}).items():
            pre_pins.append({"key": ("blk", blk["name"], tname),
                             "pos": (round(p[0], 6), round(p[1], 6))})
    for dev in drawing["devices"]:
        d = shift(dev["body_center"][axis])
        if not d:
            continue
        dev["axis"] = [[p[0] + (d if axis == 0 else 0),
                        p[1] + (d if axis == 1 else 0)] for p in dev["axis"]]
        c = list(dev["body_center"])
        c[axis] += d
        dev["body_center"] = tuple(c)
        r = list(dev["body_rect"])
        r[axis] += d
        r[axis + 2] += d
        dev["body_rect"] = r
        dev["pins"] = [mp(p) for p in dev["pins"]]
    for blk in drawing["blocks"]:
        r = blk["rect"]
        d = shift((r[axis] + r[axis + 2]) / 2.0)
        if not d:
            continue
        r = list(r)
        r[axis] += d
        r[axis + 2] += d
        blk["rect"] = r
        blk["terminals"] = {k: mp(v)
                            for k, v in (blk.get("terminals") or {}).items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = mp(blk["glyph_center"])
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [mp(p) for p in blk["anchor_pins"]]
    post_pins = {}
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            post_pins[("dev", dev["name"], idx)] = (p[0], p[1])
    for blk in drawing["blocks"]:
        for tname, p in (blk.get("terminals") or {}).items():
            post_pins[("blk", blk["name"], tname)] = (p[0], p[1])

    def wp(p):
        """端点：命中插线前的器件引脚/块端子 → 跟随其新坐标。"""
        key = (round(p[0], 6), round(p[1], 6))
        targets = {post_pins[e["key"]] for e in pre_pins if e["pos"] == key}
        return targets.pop() if len(targets) == 1 else mp(p)

    drawing["wires"] = [(
        ([wp(pts[0])] + [mp(p) for p in pts[1:-1]] + [wp(pts[-1])])
        if len(pts) > 1 else [mp(p) for p in pts], net, owner)
        for pts, net, owner in drawing["wires"]]
    drawing["nodes"] = {k: wp(v) for k, v in drawing["nodes"].items()}
    for port in drawing.get("ports") or []:
        port["pos"] = wp(port["pos"])
    # v1.14.0 S4：电源端口符号的位置也必须跟随插行/插列——旧版只平移了
    # ports/taps，power_ports 留在原位，导线端点被拉走 1 格后端口悬空
    # （G19 的 GND 端口 pin 落在引线中点，I4 成批误报）。
    for pp in drawing.get("power_ports") or []:
        if pp.get("pos"):
            pp["pos"] = mp(pp["pos"])
    if drawing.get("power_dots"):
        drawing["power_dots"] = [mp(p) for p in drawing["power_dots"]]
    for op in drawing.get("opens") or []:
        op["pos"] = wp(op["pos"])
    for key in ("supply_taps", "gnd_taps"):
        drawing[key] = [mp(p) for p in drawing.get(key) or []]
    for key in ("supply_row", "gnd_row"):
        if axis == 1 and drawing.get(key) is not None:
            drawing[key] += shift(drawing[key])


def _add_power_ports(drawing):
    """v1.14.0 S4：电源端口化——每个电源/地抽头各挂一个端口，**不画全局轨**。

    旧版把同一轨的所有抽头用一条横贯页面的干道连起来，再在中间放一个
    端口；那条干道就是用户看到的"三边框"（左竖 + 顶横 + 底横）。S4 起
    取消干道：每个抽头竖 **1.0 格** 引线（工作令 §2.1 的硬要求），末端落
    VCC（上箭头+网名）/GND（三横线）。同网靠"同名电源符号"等电位。

    必须在布局定型之后调用（riser 会改 ink bbox）。
    """
    if not drawing.get("wires"):
        return
    if drawing.get("power_ports"):
        return          # S4：每脚直挂端口已在 finish() 里生成，不再补轨端口
    supply = drawing.get("supply")
    ground = drawing.get("ground")
    supply_name = "VCC"
    for d in drawing.get("devices") or []:
        e = d.get("element") or {}
        if e.get("type") in ("V", "VAC", "I") and supply in (e.get("nodes") or []):
            supply_name = str(d.get("name") or "VCC")
            break
    ports, dots = [], []
    for net, taps, row, up, kind, label in (
            (supply, drawing.get("supply_taps"), drawing.get("supply_row"),
             True, "vcc", supply_name),
            (ground, drawing.get("gnd_taps"), drawing.get("gnd_row"),
             False, "gnd", "GND")):
        if net is None or row is None or not taps:
            continue
        xs = sorted({round(_norm_point(t)[0] * 2.0) / 2.0 for t in taps})
        for x in xs:
            end = (x, row - 1.0) if up else (x, row + 1.0)
            drawing["wires"].append(([(x, row), _norm_point(end)], net, "power"))
            dots.append(_norm_point((x, row)))
            ports.append({"net": str(net), "pos": _norm_point(end),
                          "kind": kind, "label": label})
    if ports:
        drawing["power_ports"] = ports
        drawing["power_dots"] = dots


class _State:
    def __init__(self, elements, spec, ground, supply, degree, nodes,
                 pitch=1.0):
        import schematic_v2 as v2
        self.v2 = v2
        self.elements = elements
        self.spec = spec
        # v1.14.0 S4：电源端口化只作用于**出版通道**（circuitikz / engine=v2）。
        # mpl 兼容通道与符号夹具有自己的轨表示，给它们塞端口会丢轨、
        # 把墨迹改形（P1 单体形状表、p1 集成样例）。
        self.publish = str(spec.get("engine") or "").lower() == "v2"
        self.ground = ground
        self.supply = supply
        self.degree = degree
        self.nodes = nodes
        self.pitch = float(pitch)   # 三端块 C/E 端子列距（格）
        # 行距映射：pitch >= 2 时行距也放 2 格（circuitikz 排版级标签的
        # 密度基准；修补令 P1-1）。pitch=1 恒等映射，mpl 路线零改动。
        if self.pitch >= 2.0:
            self.ROW = {"RAIL": 0.0, "C": 2.0, "B": 4.0, "E": 6.0, "GND": 8.0}
        else:
            self.ROW = {"RAIL": ROW_RAIL, "C": ROW_C, "B": ROW_B,
                        "E": ROW_E, "GND": ROW_GND}
        self.board = _Board()
        self.nodes_pos = {}
        self.devices = []
        self.blocks = []
        self.ports = []
        self.opens = []
        self.wires = []          # (points, net, owner)
        self.col_rank = {}
        self._node_claims = {}
        self.pinned_nodes = set()  # 块端子钉死的节点：坐标不随候选搬移
        self.forbidden_body_rows = {self.ROW["RAIL"], self.ROW["GND"]}  # 轨行
        self._flip_blocks = {}     # 块名 → E/C 端子上下翻转（高侧管）
        self.block_corridors = []  # 块端子出线走廊 (rect, net, owner, pin)
        self.rail_rows = {}     # 桥式轨节点 → 轨行（引线垂直落轨）
        self.manual_leads = {}  # (dev_name, pin_idx) → [折线, ...]（跳过 BFS）
        self.direct_ports = []  # S4：每脚直挂的电源/地端口（1 格引线）
        self.supply_label = "VCC"
        self._anchor_leads = []  # v1.13.0 S1+：运放"端子→实测锚点"引线（声明导线）
        self.anchor_specs = []   # D10：插列/插行后再按最终块中心生成锚点引线
        self.supply_row = self.ROW["RAIL"]
        self.gnd_row = self.ROW["GND"]
        # S5.3：出版通道走行带+干道；C3 列距由带模型替代（放置只保本体不撞）。
        # 方框/门级/IC 族仍是 S4 的专用布局与逐脚布线（S6 会给它们独立
        # 渲染器），干道只接模拟族——混用会把块图端子当普通引脚穿过。
        self.band_router = (self.pitch >= 2.0
                            and str(spec.get("engine") or "").lower() == "v2"
                            and is_analog_family(elements))

    # ---- 分类与分级 ----
    def classify(self):
        v2 = self.v2
        self.blocks_elems = []
        self.two_term = []
        for e in self.elements:
            t = e["type"]
            if t in ("PORT", "GROUND"):
                continue
            if t == "G" and len(e["nodes"]) == 2:
                # B21-3：2 节点受控源走两端件通道（to[cI] 菱形+箭头，任务书
                # H7）；4 节点的 G/E/F 仍是块。
                self.two_term.append(e)
            elif t in ("Q", "M", "J", "U", "OPAMP") or t in v2.DIGITAL \
                    or t in GLYPH_BLOCK_KINDS \
                    or t in ("IC", "BLOCK", "SUM", "E", "F"):
                self.blocks_elems.append(e)
            elif len(e["nodes"]) == 2:
                self.two_term.append(e)
            else:
                raise EmbedError("暂不支持的元件形态：%s（%s）" % (e["name"], t))

    def rank_columns(self):
        v2 = self.v2
        edges = v2._signal_edges(self.elements, self.ground, self.supply)
        adjacency = {}
        for a, b, _ in edges:
            adjacency.setdefault(a, []).append(b)
            adjacency.setdefault(b, []).append(a)
        sources = [n for n in v2.layout_sources(self.elements, self.ground,
                                                self.supply, [])
                   if n not in (self.ground, self.supply)]
        if not sources:
            sources = [self.supply if self.supply in self.nodes
                       else sorted(self.nodes)[0]]
        for n in sources:
            self.col_rank.setdefault(n, 0)
        dq = deque(sources)
        while dq:
            cur = dq.popleft()
            for nxt in adjacency.get(cur, []):
                if nxt in (self.ground, self.supply) or nxt in self.col_rank:
                    continue
                self.col_rank[nxt] = self.col_rank[cur] + 1
                dq.append(nxt)
        for n in self.nodes:
            self.col_rank.setdefault(n, 1)
        self.adjacency = adjacency

        role = {n: "mid" for n in self.nodes}
        for e in self.elements:
            ns = e["nodes"]
            if len(ns) == 2:
                for a, b in ((ns[0], ns[1]), (ns[1], ns[0])):
                    # v1.7.2 T2：电源/地节点不参与 hi/lo 角色分配——V 源的
                    # 反向遍历曾把地节点标成 "hi"（G13：VCC(1,0) 的
                    # (0→1) 方向让 role['0']='hi'），e_up 因此对"发射极接地"
                    # 的 npn 误翻转：E 端子翻到顶行，地线只能纵穿符号本体
                    # 连到底部地轨（渲染可见缺陷，预言机失明从未暴露）。
                    if a in (self.ground, self.supply):
                        continue
                    if b == self.supply and role.get(a) == "mid":
                        role[a] = "hi"
                    elif b == self.ground and role.get(a) == "mid":
                        role[a] = "lo"
            elif e["type"] in ("Q", "M", "J") and len(ns) >= 3:
                for n, r in ((ns[0], "hi"), (ns[1], "mid"), (ns[2], "lo")):
                    if n not in (self.ground, self.supply):
                        role[n] = r
        self.role = role
        self.role_row = {"hi": self.ROW["C"], "mid": self.ROW["B"],
                         "lo": self.ROW["E"]}

    # ---- 块 ----
    def place_blocks(self):
        order = sorted(self.blocks_elems,
                       key=lambda e: (min(self.col_rank.get(n, 9)
                                          for n in e["nodes"]), e["name"]))
        next_col = getattr(self, "block_col_floor", 2)
        for e in order:
            t, kind = e["type"], e["kind"]
            bx = next_col
            anchor_pins = []          # 符号锚点（U 的 -/+/out）：属符号几何
            if t in ("Q", "M", "J"):
                c_node, b_node, s_node = e["nodes"][0], e["nodes"][1], e["nodes"][2]
                # v1.13.0 S1（能力 A）：端子只从 SymbolSpec.pins 取（与渲染器落墨
                # 同源），删掉"按块框角点推断 ce_col"——旧口径 pitch=2 时 C/E 端子
                # 落在块框右缘、字形却画在框心，C/E 引线斜拉 45° 穿体。
                # 现在：字形中心 = ce_col（块框右缘列），端子 = 该中心 + pins 偏移，
                # 上下引脚（C/E、D/S、A/K）落在带内 1 格，只用轴向短引线出块。
                # 高侧管（E 接电源轨/高位）：E 端子翻到顶、C 到底，glyph 用 my 翻转。
                e_up = s_node == self.supply or self.role.get(s_node) == "hi"
                # v1.13.0 S1+：M/J 的端子取实测锚点（原生朝向已写进表里，
                # pmos 的 D 在下、S 在上）。flip 只表示"布局要求 E/S 到上方"，
                # 是否要翻端子 = flip != 原生是否已经 S 在上（同一张
                # NATIVE_C_DOWN 表，与渲染器的 yscale 判定同源）。
                _shape = kind.partition("_")[2] if kind.count("_") >= 2 else kind
                _native_c_down = sym.NATIVE_C_DOWN.get(_shape)
                if t in ("M", "J") and _native_c_down is not None:
                    orient = "my" if (e_up != _native_c_down) else "h"
                else:
                    # Q 的注册表引脚按 npn 口径（C 上/E 下）供 mpl 复用，
                    # 布局仍按 e_up 翻；镜像由渲染器按原生朝向单独决定。
                    orient = "my" if e_up else "h"
                # 字形中心 = C/E 引脚所在列 ce_col（块框右缘），与基线一致：
                # 左半格留给轨侧器件，C/E 出线列不会被器件占死。
                cx, cy = bx + max(1, int(round(self.pitch))), self.ROW["B"]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                terminals = {p["name"]: (cx + p["pos"][0], cy - p["pos"][1])
                             for p in sym.terminal_pins(kind, e.get("params"), orient)}
                names = sym.node_pin_names(kind) or ("C", "B", "E")
                node_map = {name: node for name, node in zip(names, e["nodes"])}
                # v1.13.0 S1：上/下引脚（C/E、D/S、A/K…）的**网表节点**仍落在
                # 块框上/下边界（= v1.12.0 的端子行），字形引脚在其内侧 1 格；
                # 两者之间是一条 1 格轴向引线，器件行位因此不随"端子改口径"搬家。
                # B/G 侧节点就用引脚本身（侧边只有 1 格；投影到框左缘会把
                # 该列让给节点，G7/G17 的 C1 立刻"无可用轴线"）。
                node_hint = {}
                for _nm, _nd in node_map.items():
                    _tp = terminals.get(_nm)
                    if _nd is None or _tp is None:
                        continue
                    _ox, _oy = _tp[0] - cx, _tp[1] - cy
                    if abs(_ox) > abs(_oy):
                        # v1.13.0 S1+：侧脚（G/B）的网表节点保留锚点的 x
                        # （-0.98 格），行位回到基线 cy。x 与端子一致，BFS
                        # 起点/终点同残差；y 留在整数行，oracle 的节点归属
                        # 与既有行位不搬家（jfet G 的 0.2695 只体现在引线）。
                        # S5.2：锚点 x 可能是非半格（npn B=-0.6、MOS G=-0.7），
                        # 节点吸附到最近半格；端子→节点由声明引线补 ≤0.1 格。
                        node_hint[_nd] = (_half(_tp[0]), cy)
                    elif _oy < 0:
                        node_hint[_nd] = (cx, self.ROW["C"])
                    else:
                        node_hint[_nd] = (cx, self.ROW["E"])
                self._flip_blocks[e["name"]] = e_up
                next_col = bx + 4
            elif t in ("U", "OPAMP"):
                ns = e["nodes"]
                # v1.14.0 S5.2（D3/D10 真修）：端子 = 字形锚点（symbols_anchors.json
                # 实测 in1/in2/out），不是分配框角点。块框只做碰撞/标签避让，
                # 不再产端子——旧口径"框角 + 桥引线"把 24 个运放脚留在三角形外
                # 1.31~1.45 格，引线是遮症状。
                cx, cy = bx + 1.0, self.ROW["B"]
                rect = (bx, self.ROW["C"], bx + 2, self.ROW["E"])
                _kind = kind if kind in sym.OPAMP_KINDS else "U"
                terminals = {p["name"]: (cx + p["pos"][0], cy - p["pos"][1])
                             for p in sym.terminal_pins(
                                 _kind, e.get("params"), "h")}
                node_map = {"in1": ns[0], "in2": ns[1], "out": ns[2]}
                # S5.2：网表节点落在块外半格（引脚锚点本身不一定是半格，
                # 例如 in1.y=cy-0.35）；端子→节点由声明引线补齐，端子仍是
                # 锚点本身（I14/墨迹级判据量的是端子，不是节点）。
                # S5.2/S5.3：网表节点仍留在旧端子位（块角），只把**端子**改到
                # 字形锚点——放置器是"两节点连成轴"的模型，节点若跑到锚点行，
                # 反馈电阻会被要求横穿运放（G19 R1a 无候选列）。端子→节点由
                # 干道树补一段真实引线（I14/墨迹级判据量端子，不量节点）。
                node_hint = {}
                for _t, _nd in node_map.items():
                    if _t == "in1":
                        node_hint[_nd] = (rect[0], self.ROW["C"])
                    elif _t == "in2":
                        node_hint[_nd] = (rect[0], self.ROW["E"])
                    elif _t == "out":
                        node_hint[_nd] = (rect[2], self.ROW["B"])
                next_col = bx + 4
            elif t in GLYPH_BLOCK_KINDS:
                # v1.8.6：自带固定引脚的块级符号（4/5 脚）。端子坐标不是
                # 矩形周边等分槽位，而是字形局部引脚的真实落点——否则
                # 导线连到槽位、字形引脚在别处，图上就是断的。
                import schematic_symbols as _sym
                box = _sym.bbox(kind)
                w = max(2, int(math.ceil(box[2] - box[0])))
                h = max(2, int(math.ceil(box[3] - box[1])))
                cx = bx + w / 2.0
                cy = self.ROW["B"]
                rect = (cx + box[0], cy - box[3], cx + box[2], cy - box[1])
                local_pins = _sym.pins(kind)
                terminals = {name: (cx + dx, cy - dy)
                             for name, dx, dy in local_pins}
                pins_map = dict(e.get("pins") or {})
                if not pins_map and len(e["nodes"]) == len(local_pins):
                    pins_map = {name: node for (name, _dx, _dy), node
                                in zip(local_pins, e["nodes"])}
                node_map = {name: pins_map.get(name) for name in terminals}
                node_hint = {}
                next_col = bx + w + 2
            else:
                params = dict(e["params"])
                w = max(2, int(round(float(params.get("width", 2)))))
                h = max(2, int(round(float(params.get("height", 2)))))
                pins = e["pins"] or {}
                # B21-3：侧别感知容量——_perimeter_pins 的等分槽位公式要求
                # 左右每侧至少 n+1 行、上下每侧至少 n+1 列才两两不同；
                # 旧守卫 need > 2*(h-1) 低估（L5 的 MUX d2/d3 坍缩实测）。
                # B21-5：少脚块（TRI/Block/Sum 类，左右脚合计 <= 4）拉高到
                # 至少 7 行——横向块图（L2 双 TRI、F1 三环反馈）宽高比才能
                # 压到门 D 短边 >= 5cm（长边 9cm → 容许纵横比 <= 1.8）。
                # 多脚块（MUX 等）和 IC 维持原高，避免 L5 单块图变窄。
                groups = _pin_groups(pins)
                n_lr = len(groups["left"]) + len(groups["right"])
                if t == "IC":
                    h = max(h, len(groups["left"]) + 1, len(groups["right"]) + 1)
                    # B21-5 修补：块宽按**内容长度**自适应，而不是按脚数。
                    # 固定 2cm 装不下 10pt 型号（≈0.20cm/字）+ \tiny 脚名
                    # （≈0.16cm/字）+ 两侧净距 → G22 的 IN/7805/OUT 叠成
                    # "7805UT"。宽 = 2×内距 + 左脚名 + 型号 + 右脚名 + 2×净距。
                    model = str(params.get("type") or "").strip()
                    w_l = max([len(str(k)) for k in groups["left"]] or [0])
                    w_r = max([len(str(k)) for k in groups["right"]] or [0])
                    need = (2 * 0.36 + 0.16 * w_l +
                            0.20 * max(len(model), 3) + 0.16 * w_r + 0.24)
                    w = max(w, int(math.ceil(need)))
                elif n_lr <= 4:
                    h = max(h, len(groups["left"]) + 2, len(groups["right"]) + 2, 7)
                else:
                    h = max(h, len(groups["left"]) + 1, len(groups["right"]) + 1)
                w = max(w, len(groups["top"]) + 1, len(groups["bottom"]) + 1)
                y0 = self.ROW["B"] - h // 2
                rect = (bx, y0, bx + w, y0 + h)
                terminals, node_map = _perimeter_pins(pins, rect)
                node_hint = {}
                next_col = bx + w + 2
            for tname, tpos in terminals.items():
                node = node_map.get(tname)
                if node is None:
                    continue
                npos = node_hint.get(node, tpos)
                # v1.14.0 S3：块端子出线走廊（端子→节点）登记为"本体禁区"。
                # 二端件本体不得压在任何外网块端子的出线上——否则端子引线
                # 必须从件体中穿出（G1 的 C1 正压在 Q1.C 的出线列上）。
                if not _eq(npos, tpos):
                    self.block_corridors.append({
                        "rect": (min(tpos[0], npos[0]) - 0.01,
                                 min(tpos[1], npos[1]) - 0.01,
                                 max(tpos[0], npos[0]) + 0.01,
                                 max(tpos[1], npos[1]) + 0.01),
                        "net": node, "owner": e["name"], "pin": tname})
                # 块端子接电源/地：端子到轨行的整段竖引线同样是"必经列"，
                # 二端件本体不得压上去（G25 的 R2 正压在 IC1.vcc→VCC 的
                # 引线上，BFS 起点的横向邻居被块框封死，只能穿体强连）。
                if node in (self.supply, self.ground):
                    rrow = (self.ROW["RAIL"] if node == self.supply
                            else self.ROW["GND"])
                    # 只对"顶/底边"端子成立：只有上下边端子的引线是竖直到轨。
                    # 运放/方框的 in/out 在左右边，引线是水平的，不能登记竖走廊
                    # （否则会误封整个列，G19 的 Rg 在 mpl 路线"无可用轴线"）。
                    _on_tb = ((abs(tpos[1] - rect[1]) < EPS
                               or abs(tpos[1] - rect[3]) < EPS)
                              and rect[0] + EPS < tpos[0] < rect[2] - EPS)
                    if _on_tb and abs(tpos[1] - rrow) > EPS:
                        self.block_corridors.append({
                            "rect": (tpos[0] - 0.01,
                                     min(tpos[1], rrow) - 0.01,
                                     tpos[0] + 0.01,
                                     max(tpos[1], rrow) + 0.01),
                            "net": node, "owner": e["name"], "pin": tname})
                if node in self.nodes_pos:
                    # 节点已有归属（桥式轨/共享节点）：坐标不搬，
                    # 但端子点仍按本网占用（多点节点；轨抽头/连线判定都吃它）
                    self.board.claim_point(tpos, node, "term")
                    if npos != tpos:
                        self.board.claim_point(npos, node, "term")
                    continue
                self.nodes_pos[node] = npos
                self.pinned_nodes.add(node)
                self.board.claim_point(tpos, node, "term")
                if npos != tpos:
                    self.board.claim_point(npos, node, "term")
            # 碰撞矩形按实际画迹注册（不是抽象块域），内部禁区不含端子
            if t in ("Q", "M", "J"):
                # v1.13.0 S1：字形中心 = ce_col，包络只罩住圆体，
                # 不罩引脚臂——C/E 端子（±1 格）落在包络外，引线沿法向出线。
                glyph = (cx - 0.7, cy - 0.7, cx + 0.7, cy + 0.7)
                inner = glyph
            elif t in ("U", "OPAMP"):
                # 标签/器件避让盒维持 v1.11.0 口径（±0.92，罩三角满墨）。
                glyph = (bx + 0.08, self.ROW["C"] + 0.12, bx + 1.92,
                         self.ROW["E"] - 0.12)
                # v1.13.0 S1：走线禁区取三角真实 bbox（注册表），罩到顶点；
                # 旧口径 _pad(rect,-0.5) 只到 x=bx+1.5，反馈线可贴着尖角
                # (bx+1.5..bx+2, ROW_B) 穿进三角（G24）。
                _ub = sym.bbox("U")
                inner = (cx + _ub[0], cy - _ub[3], cx + _ub[2], cy - _ub[1])
            else:
                glyph = rect
                inner = _pad(rect, -0.5)
            self.board.glyphs.append({"rect": _pad(glyph, 0.06), "owner": e["name"]})
            # 内部禁区：字形块取字形包络（端子在包络外的边界上）；
            # 边框块内缩 0.5 格（端子在周边，BFS 须能贴边走）。
            self.board.block_glyph(inner, e["name"])
            if t not in ("Q", "M", "J"):
                # 描边周界也是禁区（B21-4 走线走廊）：回线不得贴块框跑，
                # 否则与块框笔画重合被 oracle 当同一网络；端子点豁免。
                # 三端管只画字形、不画矩形框，周界没有墨迹，不设禁区。
                self.board.block_outline(rect, e["name"])
            for tpos in terminals.values():
                self.board.outline.pop(_k(tpos), None)
                self.board.inner.pop(_k(tpos), None)
            # v1.13.0 S1：端子出线格（沿引脚法向的半格）预留给本网。
            # 引线只能沿法向离开端子（lead-orthogonal），别的网络不得占用；
            # 否则端子被围死，BFS 只剩"强制 L 形穿过对端端子"的退路（G18 假短路）。
            if t in ("Q", "M", "J"):
                for tname, tpos in terminals.items():
                    node = node_map.get(tname)
                    if node is None:
                        continue
                    ddx, ddy = tpos[0] - cx, tpos[1] - cy
                    if abs(ddy) >= abs(ddx):
                        step = (0.0, math.copysign(0.5, ddy))
                    else:
                        step = (math.copysign(0.5, ddx), 0.0)
                    self.board.claim_point((tpos[0] + step[0],
                                            tpos[1] + step[1]), node, "stub")
            self.blocks.append({"name": e["name"], "kind": kind, "type": t,
                                "rect": rect, "terminals": terminals,
                                "node_map": node_map, "nodes": e["nodes"],
                                "params": dict(e["params"]), "element": e,
                                "glyph_center": ((cx, cy)
                                                 if t in ("Q", "M", "J",
                                                          "U", "OPAMP")
                                                 else None),
                                "anchor_orient": ("h" if t in ("U", "OPAMP")
                                                  else orient
                                                  if t in ("Q", "M", "J")
                                                  else None),
                                # S5.2：端子已在字形锚点上 → 渲染端不再补锚点引线。
                                # 旧路径的 `\draw (tpos) -- (Q1.C)` 在这里会退化成
                                # 零长线段；oracle 的 1pt 容差会把远端点判成"落在
                                # 零长段上"，进而把两个网并成一个（G1 C/E 假短）。
                                "anchor_exact": t in ("Q", "M", "J", "U",
                                                      "OPAMP"),
                                "anchor_pins": anchor_pins,
                                "flip": self._flip_blocks.get(e["name"], False)})

    # ---- 2 端器件 ----
    def place_two_term(self):
        sources_first = [e for e in self.two_term
                         if e["type"] in ("V", "VAC", "I")]
        rest = [e for e in self.two_term
                if e not in sources_first]

        def key(e):
            n_rail = sum(1 for n in e["nodes"]
                         if n in (self.supply, self.ground))
            # 信号路径（非轨）元件先放：它们决定节点的教科书方位
            return (0 if n_rail == 0 else 1,
                    min(self.col_rank.get(n, 9) for n in e["nodes"]),
                    e["name"])

        for e in sources_first + sorted(rest, key=key):
            self._place_one(e)

    def _place_one(self, e):
        a_node, b_node = e["nodes"][0], e["nodes"][1]
        thick = _body_thick(e["kind"])
        a_rail = a_node in (self.supply, self.ground)
        b_rail = b_node in (self.supply, self.ground)

        # 跨轨元件（源，或 hybrid-π 这类 legitimately 跨轨的电阻）：竖直占一列
        if a_rail and b_rail:
            col = 0
            while not self._column_free(col):
                col += 1
            pa, pb = (col, self.ROW["RAIL"]), (col, self.ROW["GND"])
            if self.pitch >= 2.0 and e["type"] in ("V", "VAC"):
                # 源本体下移到地轨上方（行距 2 时）：位号/数值落行 7，
                # 让开基极行输入端子（行 4）与分压下臂标签（行 6）。
                # mpl 路线不动。（居中改法实测会让 P1-3a 出现 45° 引线，
                # 故保留原行位；"空框中空"由顶/底轨的电源端口 riser 解决。）
                mid = (self.ROW["RAIL"] + self.ROW["GND"]) / 2.0
                pa, pb = (col, mid + 2.0), (col, mid + 4.0)
            self._register(e, pa, pb, a_node, b_node, thick,
                           rail_row_a=self.ROW["RAIL"],
                           rail_row_b=self.ROW["GND"])
            return

        # v1.14.0 S3：输入串联件（一脚在块 B/G、另一脚是未定位信号节点）
        # 沿输入引出线落位——先定走向、再把件嵌在段中（件是网线的一段）。
        if not a_rail and not b_rail and self._try_lane_place(
                e, a_node, b_node, thick):
            return

        # 求非轨端坐标
        if a_rail:
            pb = self._ensure_node(b_node, e)
            pa = self._rail_point(pb, a_node)
            # 轨侧分压上臂：本体置顶——注册轴缩到轨下 0.5..1.5，位号/数值
            # 离开耦合电容行（ROW_C）的走线（G17 的 R21↔C2 类挤压）；
            # 远端节点坐标不变（钉死节点照旧，非钉死节点落在缩轴端），
            # 引脚→节点由 route_all 的 BFS 引线接入。跨距不足则维持满轴。
            if pb[1] - pa[1] >= 2.5 - EPS:
                pb = (pa[0], pa[1] + 1.0)
                pa = (pa[0], pa[1] + 0.5)
        elif b_rail:
            pa = self._ensure_node(a_node, e)
            pb = self._rail_point(pa, b_node)
        elif a_node in self.nodes_pos:
            pa = self.nodes_pos[a_node]
            pb = self._ensure_node(b_node, e, partner=pa)
        elif b_node in self.nodes_pos:
            pb = self.nodes_pos[b_node]
            pa = self._ensure_node(a_node, e, partner=pb)
        else:
            pa = self._ensure_node(a_node, e)
            pb = self._ensure_node(b_node, e, partner=pa)

        # 轴候选按优先级逐一尝试：本体矩形撞了就换道（改网格，不是挪本体）。
        # 块端子钉死的节点坐标不随候选移动——引脚由 BFS 引线接到节点。
        rail_nodes = {self.supply, self.ground}
        pinned = set(self.pinned_nodes)
        last_err = None
        for pa2, pb2, bend in self._align_candidates(pa, pb, a_node, b_node,
                                                     e, thick):
            try:
                for node, final in ((a_node, pa2), (b_node, pb2)):
                    if node in rail_nodes:
                        continue  # 轨节点是虚拟行，不落坐标
                    if node in pinned:
                        continue  # 块端子节点钉死在端子坐标
                    self.nodes_pos[node] = final
                    old = self._node_claims.get(node)
                    if old is not None and not _eq(old, final):
                        key_old = _k(old)
                        if self.board.point.get(key_old) == (node, "node"):
                            del self.board.point[key_old]
                    self.board.claim_point(final, node, "node")
                    self._node_claims[node] = final
                self._register(e, pa2, pb2, a_node, b_node, thick, bend=bend,
                               rail_row_a=self.ROW["RAIL"] if a_rail else None,
                               rail_row_b=self.ROW["GND"] if b_rail else None)
                break
            except EmbedError as exc:
                last_err = exc
                continue
        else:
            raise last_err or EmbedError("元件 %s 无可用轴线" % e["name"])

    def _rail_point(self, other, rail_node):
        row = self.ROW["RAIL"] if rail_node == self.supply else self.ROW["GND"]
        # 轨端挂同一列；若该列轨点位已被占，向右找空列
        col = other[0]
        for _ in range(64):
            p = (col, row)
            held = self.board.owner(p)
            if held is None or _net_ok(held[0], rail_node):
                return p
            col += 1
        raise EmbedError("轨点位找不到空列（%s）" % rail_node)

    def _ensure_node(self, node, elem, partner=None):
        if node in self.nodes_pos:
            return self.nodes_pos[node]
        row = self.role_row.get(self.role.get(node, "mid"),
                                self.ROW["B"])
        if partner is not None:
            # 悬空/新节点：输入在块的左侧、输出在块的右侧（教科书方位）
            side = self._partner_side(elem, node, partner)
            dx = -2 if side == "left" else 2
            cand = (partner[0] + dx, row)
        else:
            cand = (2, row)
        # 让开已有占用
        for _ in range(64):
            if self._pos_free(cand, node):
                self.nodes_pos[node] = cand
                self.board.claim_point(cand, node, "node")
                self._node_claims[node] = cand
                return cand
            cand = (cand[0] + 1, cand[1])
        raise EmbedError("节点 %s 放不下" % node)

    def _other_node(self, elem, node):
        ns = elem["nodes"]
        return ns[1] if ns[0] == node else ns[0]

    def _partner_side(self, elem, node, partner):
        """新节点放左边还是右边：伙伴点是块的左缘端子 → 左；其余 → 右。"""
        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                if _eq(tpos, partner):
                    return "left" if tpos[0] <= blk["rect"][0] + EPS else "right"
        to_left = self.col_rank.get(node, 1) < self.col_rank.get(
            self._other_node(elem, node), 1)
        return "left" if to_left else "right"

    def _pos_free(self, pos, node):
        if self.board.point_in_foreign_body(pos, node):
            return False
        held = self.board.owner(pos)
        if held is not None and not _net_ok(held[0], node):
            return False
        if self.board.inner.get(_k(pos)):
            return False
        return True

    def _column_free(self, col):
        for body in self.board.bodies + self.board.glyphs:
            x0, y0, x1, y1 = body["rect"]
            if x0 - 0.2 < col < x1 + 0.2:
                return False
        return True

    def _corridor_free(self, rect, nets):
        """本体矩形不得压在外网块端子出线走廊上（自有网除外）。"""
        x0, y0, x1, y1 = rect
        for cor in self.block_corridors:
            if cor["net"] in nets:
                continue
            a, b, c, d = cor["rect"]
            if min(x1, c) - max(x0, a) > 1e-9 and min(y1, d) - max(y0, b) > 1e-9:
                return False
        return True

    def _attached_horizontal_pin(self, a_node, b_node):
        """两脚中有一脚落在块的 B/G（左右侧）端子上时，返回
        (tpos, node, blk)；否则 None。用于"输入串联件沿输入引出线放置"。

        JFET/MOS 的 G 端子可能不在节点行上（J1 的 G 有 0.2695 格原生偏移，
        节点在 (G.x, ROW_B)），所以除了 tpos==节点 的直接匹配，也认
        "同列 + 节点在块字形的 B 行"这一形态。"""
        for node in (a_node, b_node):
            if node in (self.supply, self.ground) or node not in self.pinned_nodes:
                continue
            pos = self.nodes_pos.get(node)
            if pos is None:
                continue
            for blk in self.blocks:
                bc = blk.get("glyph_center") or (
                    (blk["rect"][0] + blk["rect"][2]) / 2.0,
                    (blk["rect"][1] + blk["rect"][3]) / 2.0)
                for tname, tpos in blk["terminals"].items():
                    if tname not in ("B", "G"):
                        continue
                    if _eq(tpos, pos):
                        return tpos, node, blk
                    if (abs(tpos[0] - pos[0]) < EPS
                            and abs(pos[1] - bc[1]) < EPS):
                        return tpos, node, blk
        return None

    def _try_lane_place(self, e, a_node, b_node, thick):
        """v1.14.0 S3：串联件"成为自己网线的一段"。

        两脚之一钉在块 B/G 端子上、另一脚是**尚未定位的信号节点**时，
        把件横放在该端子的同一行上、沿端子外法向从近到远滑，取第一段
        本体空闲的区间：近脚→端子沿行直连，远脚即另一节点。
        这样件本体天然在自己网上，块端子的出线列不会被件体横穿。"""
        hit = self._attached_horizontal_pin(a_node, b_node)
        if hit is None:
            return False
        tpos, pinned, blk = hit
        other = b_node if pinned == a_node else a_node
        if other in (self.supply, self.ground) or other in self.nodes_pos:
            return False
        bc = blk.get("glyph_center") or (
            (blk["rect"][0] + blk["rect"][2]) / 2.0,
            (blk["rect"][1] + blk["rect"][3]) / 2.0)
        dx, dy = tpos[0] - bc[0], tpos[1] - bc[1]
        if abs(dx) <= abs(dy) or abs(dx) < EPS:
            return False
        n = 1.0 if dx > 0 else -1.0
        row = self.nodes_pos[pinned][1]
        for off in range(1, 9):
            # 本体中心吸附到 0.5 格：端子 x 可能带符号原生偏移（BJT/MOS/JFET
            # 的 0.19~0.2695 格），若直接 ±off 会在图上新增非半格自由折点，
            # 触犯 layout-rule 的"金标准 off-halfgrid 不新增"。
            center = round((tpos[0] + n * (off + 0.5)) * 2.0) / 2.0
            near = (_norm_point((center - n * 0.5, row)))
            far = (_norm_point((center + n * 0.5, row)))
            if abs(near[0] - tpos[0]) < 0.2:
                continue
            rect = (min(near[0], far[0]), row - thick / 2.0,
                    max(near[0], far[0]), row + thick / 2.0)
            if not self._pos_free(near, pinned) or not self._pos_free(far, other):
                continue
            # 远脚外侧再留 0.5 格作为另一节点的落点：route_all 会画一段
            # 0.5 格真引线（不能把节点与引脚重合——重合时零长连接不产线段，
            # probe I4 会判该引脚"无导线"）。
            other_pos = (_norm_point((far[0] + n * 0.5, row)))
            if not self._pos_free(other_pos, other):
                continue
            if not self.board.rect_free(rect, e["name"]):
                continue
            if not self._corridor_free(rect, (a_node, b_node)):
                continue
            pa, pb = (near, far) if pinned == a_node else (far, near)
            self.nodes_pos[other] = other_pos
            self.board.claim_point(other_pos, other, "node")
            self._node_claims[other] = other_pos
            self._register(e, pa, pb, a_node, b_node, thick)
            return True
        return False

    def _rect_for(self, axis_a, axis_b, thick):
        """给定轴返回本体矩形（与 _register 同式）；轴长不足返回 None。"""
        if axis_a[1] == axis_b[1]:
            span = abs(axis_b[0] - axis_a[0])
            if span < BODY_LEN - EPS:
                return None
            mid = (axis_a[0] + axis_b[0]) / 2.0
            return (mid - 0.5, axis_a[1] - thick / 2.0,
                    mid + 0.5, axis_a[1] + thick / 2.0)
        if axis_a[0] == axis_b[0]:
            span = abs(axis_b[1] - axis_a[1])
            if span < BODY_LEN - EPS:
                return None
            mid = (axis_a[1] + axis_b[1]) / 2.0
            return (axis_a[0] - thick / 2.0, mid - 0.5,
                    axis_a[0] + thick / 2.0, mid + 0.5)
        return None

    def _axis_ok(self, pa, pb, bend, a_node, b_node, e, thick):
        """轴候选校验：端点可用 + 本体矩形不撞已有符号 + 引脚不落外网点。"""
        name = e["name"]
        if not self._pos_free(pa, a_node) or not self._pos_free(pb, b_node):
            return False
        if bend is not None:
            if not self._pos_free(bend, a_node):
                return False
            pa, pb = pa, bend
        rect = self._rect_for(pa, pb, thick)
        if rect is None:
            return False
        # v1.14.0 S3：本体不得压在外网块端子出线走廊上（端子引线必经列）。
        if not self._corridor_free(rect, (a_node, b_node)):
            return False
        # 引脚（本体短边中点）不得落在其他网络的点上
        if pa[1] == pb[1]:
            sign = 1.0 if pb[0] >= pa[0] else -1.0
            mid = (pa[0] + pb[0]) / 2.0
            pins = ((mid - sign * 0.5, pa[1]), (mid + sign * 0.5, pa[1]))
        else:
            sign = 1.0 if pb[1] >= pa[1] else -1.0
            mid = (pa[1] + pb[1]) / 2.0
            pins = ((pa[0], mid - sign * 0.5), (pa[0], mid + sign * 0.5))
        for pin, node in zip(pins, (a_node, b_node)):
            if not self._pos_free(pin, node):
                return False
        # 轨行保护：水平本体（长边平行轨）压在轨行带上即拒——
        # 轨段会被整个含进本体导致 oracle 丢段/引线被围；
        # 垂直本体跨轨合法（轨段从本体端部穿出，不被完全包含）
        if self.forbidden_body_rows and (rect[2] - rect[0]) > (rect[3] - rect[1]):
            cy = (rect[1] + rect[3]) / 2.0
            for r in self.forbidden_body_rows:
                if abs(cy - r) < 0.3:
                    return False
        # C3 列距（pitch>=2）：竖直薄器件（宽<=0.6）的列中心须与已有
        # 块中心/竖直薄器件中心 >= 2 格。IC 脚直落的器件（cv/out→地）
        # 靠 _align_candidates 的 ±1 候选找合法列，BFS 从脚横出接器件。
        if (self.pitch >= 2.0 and thick <= 0.6
                and pa[0] == pb[0]
                and not self.band_router
                and not self._vertical_column_ok(pa[0], name)):
            return False
        return self.board.rect_free(rect, name)

    def _vertical_column_ok(self, col, owner, cy=None):
        """C3：竖直薄器件列 col 须满足列距约束。

        与 assert_pitch 同口径：
        - 同列（|col-c| <= 0.25）：允许（同组堆叠，竖向间距另查）；
        - 异列但 0.25 < |col-c| < 2.0：拒（两组太近）。
        块列中心：Q/M/J 用 C/E 端子中点，其余用矩形中心。
        """
        cols = []
        for blk in self.blocks:
            tset = blk.get("terminals", {})
            pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
            if blk.get("type") in ("Q", "M", "J") and len(pair) >= 2:
                cx = sum(t[0] for t in pair) / len(pair)
            else:
                r = blk["rect"]
                cx = (r[0] + r[2]) / 2.0
            cols.append(cx)
        for body in self.board.bodies:
            if body.get("owner") == owner:
                continue
            r = body["rect"]
            w = r[2] - r[0]
            h = r[3] - r[1]
            if h >= w * 0.9 and w <= 0.6:
                cols.append((r[0] + r[2]) / 2.0)
        for c in cols:
            gap = abs(col - c)
            if 0.25 < gap < 2.0 - 1e-9:
                return False
        return True

    def _align_candidates(self, pa, pb, a_node, b_node, e, thick):
        """轴线候选（有序）：行/列扫描（吸附与让道）→ 加长 → 犬腿。"""
        out = []
        seen = set()

        def push(p, q, bend=None):
            key = (_k(p), _k(q), _k(bend) if bend else None)
            if key in seen:
                return
            seen.add(key)
            if self._axis_ok(p, q, bend, a_node, b_node, e, thick):
                out.append((p, q, bend))

        aligned = pa[0] == pb[0] or pa[1] == pb[1]
        if aligned:
            push(pa, pb)
        # 水平轴：行取两节点行及 ±1/±2（吸附 + 让道 + 运放反馈跨顶）
        rows = [pa[1], pb[1], pa[1] - 1, pa[1] + 1, pb[1] - 1, pb[1] + 1,
                pa[1] - 2, pa[1] + 2, pb[1] - 2, pb[1] + 2]
        seen_row = set()
        for row in rows:
            if row in seen_row or row < -2:
                continue
            seen_row.add(row)
            push((pa[0], row), (pb[0], row))
        # 垂直轴：列取两节点列及 ±1/±2/±3/±4。
        # C3 列距由 _axis_ok 中的 _vertical_column_ok 在 pitch>=2 时强制；
        # 保留 ±1..±4 候选，让 IC 脚直落器件（cv/out→地）和运放输入电容
        # 能绕过相邻块/器件找到 >= 2 列距的合法列。
        cols = [pa[0], pb[0],
                pa[0] - 1, pa[0] + 1, pb[0] - 1, pb[0] + 1,
                pa[0] - 2, pa[0] + 2, pb[0] - 2, pb[0] + 2,
                pa[0] - 3, pa[0] + 3, pb[0] - 3, pb[0] + 3,
                pa[0] - 4, pa[0] + 4, pb[0] - 4, pb[0] + 4]
        seen_col = set()
        for col in cols:
            if col in seen_col or col < -2:
                continue
            seen_col.add(col)
            push((col, pa[1]), (col, pb[1]))
        # 沿信号方向加长 1~2 格
        if pa[1] == pb[1]:
            d = 1 if pb[0] >= pa[0] else -1
            push(pa, (pb[0] + d, pa[1]))
            push(pa, (pb[0] + 2 * d, pa[1]))
        elif pa[0] == pb[0]:
            d = 1 if pb[1] >= pa[1] else -1
            push(pa, (pa[0], pb[1] + d))
            push(pa, (pa[0], pb[1] + 2 * d))
        # 自节点延伸臂（钉死端子的下落/横出：RE 落 VEE、反馈网络等）
        for d in (1, -1, 2, -2):
            push(pa, (pa[0], pa[1] + d))
            push(pa, (pa[0] + d, pa[1]))
            push(pb, (pb[0], pb[1] + d))
            push(pb, (pb[0] + d, pb[1]))
        # 犬腿：本体在 a 的行/列上，引线拐弯到 b
        for bend in ((pb[0], pa[1]), (pa[0], pb[1])):
            b2 = bend
            if not self._pos_free(b2, a_node):
                b2 = (b2[0] + 1, b2[1])
            if self._pos_free(b2, a_node):
                push(pa, pb, b2)
        # 兜底：未对齐原样（轴长可能不足，让 _register 报明确错误）
        push(pa, pb)
        return out

    def _crosses_body(self, p1, p2, net):
        x0, x1 = sorted((p1[0], p2[0]))
        y0, y1 = sorted((p1[1], p2[1]))
        for body in self.board.bodies:
            nets = body["nets"]
            bx0, by0, bx1, by1 = body["rect"]
            if (isinstance(nets, tuple) and net in nets) or nets == net:
                continue
            if bx0 + 0.15 < x1 and bx1 - 0.15 > x0 and by0 < y1 and by1 > y0:
                return True
        return False

    def _reserve_rail_corridor(self, pin, node, rrow):
        """轨引线走廊预留：轨侧引脚到轨行的竖直半格边，登记为本轨网占用。"""
        if rrow is None or abs(pin[1] - rrow) < EPS:
            return
        y0, y1 = sorted((pin[1], rrow))
        steps = int(round((y1 - y0) * 2))
        for s in range(steps):
            a = (pin[0], y0 + s * 0.5)
            b = (pin[0], y0 + (s + 1) * 0.5)
            self.board.edge[frozenset((_k(a), _k(b)))] = (node, "wire")
            self.board.point.setdefault(_k(a), (node, "wire"))
            self.board.point.setdefault(_k(b), (node, "wire"))

    def _register(self, e, pa, pb, a_node, b_node, thick, bend=None,
                  rail_row_a=None, rail_row_b=None):
        name = e["name"]
        if bend is not None:
            # 犬腿：本体在 pa 的行上，轴向 pa→bend
            axis_a, axis_b = pa, bend
        else:
            axis_a, axis_b = pa, pb
        if axis_a[1] == axis_b[1]:
            orient_axis = "h"
            sign = 1.0 if axis_b[0] >= axis_a[0] else -1.0
            span = abs(axis_b[0] - axis_a[0])
            if span < BODY_LEN - EPS:
                raise EmbedError("元件 %s 轴长 %.2f < 1 格（需改网格）" % (name, span))
            mid = (axis_a[0] + axis_b[0]) / 2.0
            rect = (mid - 0.5, axis_a[1] - thick / 2.0,
                    mid + 0.5, axis_a[1] + thick / 2.0)
            pin_a = (mid - sign * 0.5, axis_a[1])
            pin_b = (mid + sign * 0.5, axis_a[1])
            orient = "h" if sign > 0 else "180"
        else:
            orient_axis = "v"
            sign = 1.0 if axis_b[1] >= axis_a[1] else -1.0
            span = abs(axis_b[1] - axis_a[1])
            if span < BODY_LEN - EPS:
                raise EmbedError("元件 %s 轴长 %.2f < 1 格（需改网格）" % (name, span))
            mid = (axis_a[1] + axis_b[1]) / 2.0
            rect = (axis_a[0] - thick / 2.0, mid - 0.5,
                    axis_a[0] + thick / 2.0, mid + 0.5)
            pin_a = (axis_a[0], mid - sign * 0.5)
            pin_b = (axis_a[0], mid + sign * 0.5)
            # 行号向下增大：a 在上（sign>0）→ 引脚 1 在数据坐标上方 → orient "270"
            orient = "270" if sign > 0 else "v"
        rect = tuple(round(v, 6) for v in rect)
        if not self.board.rect_free(rect, name):
            raise EmbedError("元件 %s 本体与已有符号重叠：%s" % (name, rect))
        if not self._corridor_free(rect, (a_node, b_node)):
            raise EmbedError("元件 %s 本体压在块端子出线上：%s" % (name, rect))
        # 器件自己的轨侧引线（引脚→轨行）也不得穿过别的本体：G19 的 R3b
        # 直接叠在 R2a 正上方，地引线只能穿 R2a 强连。换列即可避开。
        for _pin, _rrow in ((pin_a, rail_row_a), (pin_b, rail_row_b)):
            if _rrow is None or abs(_pin[1] - _rrow) < EPS:
                continue
            cr = (_pin[0] - 0.01, min(_pin[1], _rrow),
                  _pin[0] + 0.01, max(_pin[1], _rrow))
            for _b in self.board.bodies:
                _a, _bb, _c, _d = _b["rect"]
                if (min(cr[2], _c) - max(cr[0], _a) > 1e-9
                        and min(cr[3], _d) - max(cr[1], _bb) > 1e-9):
                    raise EmbedError("元件 %s 轨引线穿过本体 %s"
                                     % (name, _b.get("owner")))
        # v1.14.0 S3 备注：曾在此加"I12 本体不得压他人引脚"的硬拒绝，
        # 实测换轴候选会把引线拉断/短接（G16/G17 oracle short，I4 3→10），
        # 属"挪一点试试"，已回退。I12 必须由 §4 带+gutter 摆位从构造上保证。
        # v1.7.2 T2：引脚点按**具体引脚网**登记（旧口径登记本体网对，且
        # 忽略 claim_point 的冲突返回值——G19 的 Rg.2(网5) 静默压在
        # R1b.2(网6) 的同一点上，墨迹物理短接两个网络，预言机判 short）。
        # 先校验后提交：任一引脚被他网占用 → EmbedError，_place_one 换轴候选。
        held_a = self.board.point.get(_k(pin_a))
        held_b = self.board.point.get(_k(pin_b))
        ok_a = held_a is None or _net_ok(held_a[0], a_node)
        ok_b = held_b is None or _net_ok(held_b[0], b_node)
        if not (ok_a and ok_b):
            raise EmbedError(
                "元件 %s 引脚点被他网占用：%s%s / %s%s"
                % (name, pin_a, "" if ok_a else "(占:%s)" % (held_a,),
                   pin_b, "" if ok_b else "(占:%s)" % (held_b,)))
        self.board.bodies.append({"rect": rect, "owner": name,
                                  "nets": (a_node, b_node)})
        self.board.block_body(rect, orient_axis, (a_node, b_node))
        self.board.claim_point(pin_a, a_node, "pin")
        self.board.claim_point(pin_b, b_node, "pin")
        # S4：电源脚改为"每脚直挂端口 + 1 格引线"，不再预留到轨行的竖直走廊。
        self.devices.append({
            "name": name, "kind": e["kind"], "type": e["type"],
            "orient": orient, "a_node": a_node, "b_node": b_node,
            "axis": (_norm_point(axis_a), _norm_point(axis_b)),
            "body_center": ((rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0),
            "body_rect": rect,
            "pins": [_norm_point(pin_a), _norm_point(pin_b)],
            "params": dict(e.get("params") or {}),
            "element": e, "value": e.get("value"),
        })
        # 节点坐标回写（轨节点/块端子钉死节点除外；bend 时 pb 由引线 BFS 连接）
        for node, pos in ((a_node, pa), (b_node, pb)):
            if node in (self.supply, self.ground) or node in self.pinned_nodes:
                continue
            self.nodes_pos.setdefault(node, pos)

    # ---- 悬空端 / 端口 ----
    def assign_opens(self):
        for e in self.elements:
            t = e["type"]
            if t not in ("PORT", "GROUND") :
                continue
            node = e["nodes"][0]
            pos = self.nodes_pos.get(node)
            if pos is None:
                raise EmbedError("端口 %s 的节点 %s 无坐标" % (e["name"], node))
            if t == "PORT":
                pos = self._port_off_terminal(e["name"], node, pos)
            self.ports.append({"name": e["name"], "node": node, "pos": pos,
                               "ground": t == "GROUND", "pin": t == "PORT"})
        for node in self.nodes:
            if node in (self.supply, self.ground) or node in self.nodes_pos:
                continue
            raise EmbedError("节点 %s 无坐标（internal）" % node, code="internal")
        # 度为 1 的非轨节点 → 开路端（画空心端子）
        for node, pos in self.nodes_pos.items():
            if node in (self.supply, self.ground):
                continue
            if self.degree.get(node, 0) == 1:
                self.opens.append({"node": node, "pos": pos})
        # spec["port_names"]（B19-5 §3）：不进 netlist 的端口名。给已定位
        # 节点补 Vin/Vout 标注，但不作为 PORT 元件参与源列排序——布局
        # 零扰动（探针实测 netlist 加 PORT 会把 G17 列距重排成红）。
        for node, pname in (self.spec.get("port_names") or {}).items():
            pos = self.nodes_pos.get(str(node))
            if pos is None:
                raise EmbedError("port_names 的节点 %s 无坐标" % node)
            self.ports.append({"name": str(pname), "node": str(node),
                               "pos": pos, "ground": False, "pin": False})

    def _port_off_terminal(self, name, node, pos):
        """B21-4：端口落在块端子上 = 零长连接（route_all 的 _eq 直接 continue，
        不产生 segment → oracle 数分量时缺一个网 → 判短接，L2/L5）。

        沿"块中心 → 端子"的主轴方向外推 1 格，并补一条真引线。
        """
        for blk in self.blocks:
            for tpos in blk["terminals"].values():
                if not _eq(pos, tpos):
                    continue
                rect = blk["rect"]
                # 端子必在矩形周界上：按所在边取外法向（= 块中心→端子的主轴
                # 方向的正交投影；比"取主轴"稳，L5 的左侧端子列不会被推到
                # 相邻端子上）
                if abs(pos[0] - rect[0]) < EPS:
                    off = (-1.0, 0.0)
                elif abs(pos[0] - rect[2]) < EPS:
                    off = (1.0, 0.0)
                elif abs(pos[1] - rect[1]) < EPS:
                    off = (0.0, -1.0)
                elif abs(pos[1] - rect[3]) < EPS:
                    off = (0.0, 1.0)
                else:
                    cx = (rect[0] + rect[2]) / 2.0
                    cy = (rect[1] + rect[3]) / 2.0
                    dx, dy = pos[0] - cx, pos[1] - cy
                    if abs(dx) >= abs(dy):
                        off = (1.0 if dx > 0 else -1.0, 0.0)
                    else:
                        off = (0.0, 1.0 if dy > 0 else -1.0)
                ppos = (pos[0] + off[0], pos[1] + off[1])
                try:
                    self._add_run([pos, ppos], node, name)
                except EmbedError:
                    self._add_run([pos, ppos], node, name, force=True)
                return ppos
        return pos

    # ---- 走线 ----
    def _power_tap(self, pin, node, outward):
        """S4：电源/地脚直挂端口——从引脚沿"背离本体"方向拉 1 格引线，
        末端放 VCC/GND 符号。首选外法向；该侧被外网占住时依次换另三向，
        保证引线不穿他网（G19 的端口贴脚曾被 U 输出点占住）。"""
        snet = str(node)
        ox, oy = _norm_point(outward)
        dirs = [(ox, oy)]
        for d in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            if d != (ox, oy):
                dirs.append(d)
        for dx, dy in dirs:
            end = _norm_point((pin[0] + dx, pin[1] + dy))
            if not self._pos_free(end, snet):
                continue
            try:
                self._add_run([pin, end], snet, "power")
            except EmbedError:
                continue
            kind = "vcc" if snet == str(self.supply) else "gnd"
            label = self.supply_label if kind == "vcc" else "GND"
            self.direct_ports.append({"net": snet, "pos": end,
                                      "kind": kind, "label": label})
            if kind == "vcc":
                self.supply_taps.append(end)
            else:
                self.gnd_taps.append(end)
            return
        # 四向都占：仍然按外法向强制落一个端口（电力连通优先，lint 兜底）
        end = _norm_point((pin[0] + ox, pin[1] + oy))
        self._add_run([pin, end], snet, "power", force=True)
        kind = "vcc" if snet == str(self.supply) else "gnd"
        label = self.supply_label if kind == "vcc" else "GND"
        self.direct_ports.append({"net": snet, "pos": end,
                                  "kind": kind, "label": label})
        if kind == "vcc":
            self.supply_taps.append(end)
        else:
            self.gnd_taps.append(end)

    def _rail_target(self, pin, node, rrow):
        """轨行上的引线落点：目标点被外网占了就沿轨行爬行找空位。"""
        base = (pin[0], rrow)
        held = self.board.owner(base)
        if held is None or _net_ok(held[0], node):
            return base
        for d in (1, -1, 2, -2, 3, -3, 4, -4):
            cand = (pin[0] + d, rrow)
            held = self.board.owner(cand)
            if held is None or _net_ok(held[0], node):
                ek = frozenset((_k(base), _k(cand)))
                blocked = False
                for s in range(abs(d) * 2):
                    p = (base[0] + (cand[0] - base[0]) * s / (abs(d) * 2),
                         rrow)
                    h2 = self.board.owner((round(p[0] * 2) / 2, rrow))
                    if h2 is not None and not _net_ok(h2[0], node):
                        blocked = True
                        break
                if not blocked:
                    return cand
        return base

    def _axial_stub(self, dev, pin):
        """器件引脚轴向坐标带 .25 尾数时，返回"沿轴走到最近半格"的点。

        只在引脚确实偏离半格时给值；返回点用于 BFS 起点（避免在 .25 行/
        列上横走产生非半格自由折点）。"""
        def _quarter_tail(v):
            """v 恰好落在 x.25 / x.75（偏离半格 ~0.25）才需要轴向让位。

            0.02 这类微小尾数是摆位精度问题，不该靠"拉 0.5 格引线"绕，
            否则会横穿邻网（实测 G2 假短路）。"""
            f = abs(v * 2.0 - round(v * 2.0))
            return 0.35 < f < 0.65
        pins = dev.get("pins") or []
        if len(pins) < 2:
            return None
        bc = dev.get("body_center") or (0.0, 0.0)
        same_x = abs(pins[0][0] - pins[1][0]) < 1e-6
        same_y = abs(pins[0][1] - pins[1][1]) < 1e-6
        if same_x:
            if not _quarter_tail(pin[1]):
                return None
            up = pin[1] >= bc[1]
            h = (math.ceil(pin[1] * 2.0 - 1e-9) if up
                 else math.floor(pin[1] * 2.0 + 1e-9)) / 2.0
            cand = (pin[0], h)
        elif same_y:
            if not _quarter_tail(pin[0]):
                return None
            right = pin[0] >= bc[0]
            h = (math.ceil(pin[0] * 2.0 - 1e-9) if right
                 else math.floor(pin[0] * 2.0 + 1e-9)) / 2.0
            cand = (h, pin[1])
        else:
            return None
        if not self._pos_free(cand, str(dev.get("a_node"))
                              if _eq(pin, pins[0]) else str(dev.get("b_node"))):
            return None
        return cand

    def _lead_route(self, pin, target, node, rrow=None):
        """BFS 到 target；轨连接失败时沿轨行爬行重试；再不行 L 形强制连。
        返回 (path, target, force)。"""
        path = _route(self.board, pin, target, node)
        if path is not None:
            return path, target, False
        if rrow is not None:
            for d in (1, -1, 2, -2, 3, -3, 4, -4):
                alt = (target[0] + d, rrow)
                if abs(alt[0] - pin[0]) < 0.25 and abs(alt[1] - pin[1]) < 0.25:
                    continue
                held = self.board.owner(alt)
                if held is not None and not _net_ok(held[0], node):
                    continue
                path = _route(self.board, pin, alt, node)
                if path is not None:
                    return path, alt, False
        for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5)):
            alt = (target[0] + dx, target[1] + dy)
            held = self.board.owner(alt)
            if held is not None and not _net_ok(held[0], node):
                continue
            path = _route(self.board, pin, alt, node)
            if path is not None:
                return path + [target], target, True
        # 最后手段：L 形直连（可能交叉，lint R11 兜底；电气连通性优先）
        if abs(target[0] - pin[0]) > abs(target[1] - pin[1]):
            corner = (target[0], pin[1])
        else:
            corner = (pin[0], target[1])
        return [pin, corner, target], target, True

    def _nodes_off_bodies(self):
        """节点代表点落在某器件**体内**（非引脚）时，挪到最近的空格点。

        典型：G24 的 node5=(0,7) 恰好是 Rp 本体中心，三条引线都汇到体内
        → I2 穿体。节点只表示"网的代表坐标"，不要求固定格点；挪半格即可。
        """
        rects = [d["body_rect"] for d in self.devices]
        rects += [b["rect"] for b in self.blocks]
        pin_pts = {(_k(p)) for d in self.devices for p in d["pins"]}
        for node, pos in list(self.nodes_pos.items()):
            if _k(pos) in pin_pts:
                continue
            def inside(p):
                return any(r[0] + 0.01 < p[0] < r[2] - 0.01
                           and r[1] + 0.01 < p[1] < r[3] - 0.01
                           for r in rects)
            if not inside(pos):
                continue
            for dx, dy in ((0.5, 0), (-0.5, 0), (0, 0.5), (0, -0.5),
                           (1.0, 0), (-1.0, 0), (0, 1.0), (0, -1.0)):
                cand = _norm_point((pos[0] + dx, pos[1] + dy))
                if not inside(cand) and self._pos_free(cand, node):
                    self.nodes_pos[node] = cand
                    break

    # ---- v1.14.0 S5.3：行带 + 干道布线（P0-3）----
    # 每个信号网一棵树：所有端点（引脚/端子/端口落点）按 H 或 V 干道汇到
    # 一行/一列，支路只沿法向落到干道；干道 = 该网端点跨度 ×(1+ε)。
    # 与旧逐脚 Dijkstra 的区别：路径先构造（只走自由行/列与 gutter），
    # 再做占用登记——"不穿体"是构造保证，不是碰撞检测兜底。
    def _outward(self, blk, tpos):
        """块端点 → 外法向（与旧块电源端口同口径）。"""
        x0, y0, x1, y1 = blk["rect"]
        if (abs(tpos[1] - y0) <= EPS and x0 + EPS < tpos[0] < x1 - EPS):
            return (0.0, -1.0)
        if (abs(tpos[1] - y1) <= EPS and x0 + EPS < tpos[0] < x1 - EPS):
            return (0.0, 1.0)
        if (abs(tpos[0] - x0) <= EPS and y0 + EPS < tpos[1] < y1 - EPS):
            return (-1.0, 0.0)
        if (abs(tpos[0] - x1) <= EPS and y0 + EPS < tpos[1] < y1 - EPS):
            return (1.0, 0.0)
        bc = blk.get("glyph_center") or ((x0 + x1) / 2.0, (y0 + y1) / 2.0)
        dx, dy = tpos[0] - bc[0], tpos[1] - bc[1]
        if abs(dx) >= abs(dy) and abs(dx) > EPS:
            return (1.0 if dx > 0 else -1.0, 0.0)
        return (0.0, 1.0 if dy > 0 else -1.0)

    def _terminal_escape(self, blk, tpos):
        """块端点 → 半格放线点（沿外法向 0.5 格，法向维吸附半格）。"""
        ox, oy = self._outward(blk, tpos)
        if abs(ox) > EPS:
            return (_half(tpos[0] + ox * 0.5), tpos[1])
        return (tpos[0], _half(tpos[1] + oy * 0.5))

    def _pin_escape(self, dev, pin):
        bc = dev.get("body_center") or (
            (dev["pins"][0][0] + dev["pins"][-1][0]) / 2.0,
            (dev["pins"][0][1] + dev["pins"][-1][1]) / 2.0)
        dx, dy = pin[0] - bc[0], pin[1] - bc[1]
        if abs(dx) >= abs(dy) and abs(dx) > EPS:
            return (pin[0] + (0.5 if dx > 0 else -0.5), pin[1])
        return (pin[0], pin[1] + (0.5 if dy > 0 else -0.5))

    def _adjust_escape(self, pin, esc, node, owner=""):
        """放线点必须"从引脚一路走到它"不碰异网占用。

        端子=锚点后，anchor 常与相邻器件的引脚桩只差 0.1~0.2 格；只按点判
        会把放线点留在异网桩上/让引线穿桩。这里按**整段**判定，并在原方向
        被占时换法向（G13 的 RL 射极沿 x=3 向下会穿过基极桩）。
        """
        dirs = [(esc[0] - pin[0], esc[1] - pin[1])]
        for d in ((1.0, 0.0), (-1.0, 0.0), (0.0, 1.0), (0.0, -1.0)):
            k = 0.5
            if abs(d[0]) > 0:
                dirs.append((d[0] * k, 0.0))
            else:
                dirs.append((0.0, d[1] * k))
        rects = [(tuple(d["body_rect"]), d["name"]) for d in self.devices]
        rects += [(tuple(b["rect"]), b["name"]) for b in self.blocks]
        for dx, dy in dirs:
            p = (pin[0] + dx, pin[1] + dy)
            inside_other = any(
                own != owner and x0 + 0.02 < p[0] < x1 - 0.02
                and y0 + 0.02 < p[1] < y1 - 0.02
                for (x0, y0, x1, y1), own in rects)
            if inside_other:
                continue
            steps = max(1, int(round(max(abs(dx), abs(dy)) / 0.5)))
            ok = True
            for s in range(1, steps + 1):
                q = (pin[0] + dx * s / steps, pin[1] + dy * s / steps)
                held = self.board.owner(q)
                if held is not None and not _net_ok(held[0], node):
                    ok = False
                    break
            if ok:
                return p
        return esc

    def _band_rects(self):
        rects = [(tuple(d["body_rect"]), d["name"]) for d in self.devices]
        rects += [(tuple(b["rect"]), b["name"]) for b in self.blocks]
        return rects

    def _h_free(self, y, x0, x1, node, rects):
        lo, hi = min(x0, x1), max(x0, x1)
        for (a, b, c, d), _owner in rects:
            if b + 0.05 < y < d - 0.05 and min(hi, c) - max(lo, a) > 0.05:
                return False
        steps = max(1, int(round((hi - lo) / 0.5)))
        for s in range(steps + 1):
            p = (lo + (hi - lo) * s / steps, y)
            held = self.board.owner(p)
            if held is not None and not _net_ok(held[0], node):
                return False
        return True

    def _v_free(self, x, y0, y1, node, rects):
        lo, hi = min(y0, y1), max(y0, y1)
        for (a, b, c, d), _owner in rects:
            if a + 0.05 < x < c - 0.05 and min(hi, d) - max(lo, b) > 0.05:
                return False
        steps = max(1, int(round((hi - lo) / 0.5)))
        for s in range(steps + 1):
            p = (x, lo + (hi - lo) * s / steps)
            held = self.board.owner(p)
            if held is not None and not _net_ok(held[0], node):
                return False
        return True

    def _route_tree(self, node, items):
        """items: [(pin, escape, owner)]；按 H/V 干道选一条最短可行树。"""
        pins = []
        seen = set()
        for pin, esc, owner in items:
            # 去重必须按**精确坐标**：锚点与块角可只差 0.15 格（U.out 3.85 vs
            # 节点 4.0），按半格键去重会把真实引脚吞掉（G24 out 悬空）。
            k = (round(pin[0], 6), round(pin[1], 6))
            if k in seen:
                continue
            seen.add(k)
            pins.append((_norm_point(pin), _norm_point(esc), owner))
        if not pins:
            return
        esc_pts = [e for _p, e, _o in pins]
        xs = [p[0] for p in esc_pts]
        ys = [p[1] for p in esc_pts]
        rects = self._band_rects()
        best = None

        def consider_h(y):
            nonlocal best
            if not self._h_free(y, min(xs), max(xs), node, rects):
                return
            for (pin, e, owner) in pins:
                if not _eq(pin, e) and not self._seg_clear(
                        pin, e, rects, {(owner, tuple(pin))}, node):
                    return
                if not self._v_free(e[0], e[1], y, node, rects):
                    return
            cost = (max(xs) - min(xs)) + sum(abs(e[1] - y) for e in esc_pts)
            if best is None or cost < best[0] - 1e-9:
                best = (cost, "h", y)

        def consider_v(x):
            nonlocal best
            if not self._v_free(x, min(ys), max(ys), node, rects):
                return
            for (pin, e, owner) in pins:
                if not _eq(pin, e) and not self._seg_clear(
                        pin, e, rects, {(owner, tuple(pin))}, node):
                    return
                if not self._h_free(e[1], e[0], x, node, rects):
                    return
            cost = (max(ys) - min(ys)) + sum(abs(e[0] - x) for e in esc_pts)
            if best is None or cost < best[0] - 1e-9:
                best = (cost, "v", x)

        rows = {_half(y) for y in ys}
        lo, hi = min(ys), max(ys)
        v = _half(lo)
        while v <= hi + 1e-9:
            rows.add(v)
            v += 0.5
        rows.update((_half(lo - 0.5), _half(hi + 0.5)))
        for y in sorted(rows):
            consider_h(y)
        cols = {_half(x) for x in xs}
        lo, hi = min(xs), max(xs)
        v = _half(lo)
        while v <= hi + 1e-9:
            cols.add(v)
            v += 0.5
        cols.update((_half(lo - 0.5), _half(hi + 0.5)))
        for x in sorted(cols):
            consider_v(x)

        if best is None:
            self._route_tree_mst(node, pins)
            return
        _cost, orient, line = best
        # 引脚 → 放线点（沿法向的短引线；端点重合则不画）
        for pin, esc, owner in pins:
            if not _eq(pin, esc):
                self._band_add([pin, esc], node, owner)
        if orient == "h":
            cut = sorted({e[0] for _p, e, _o in pins})
            for a, b in zip(cut, cut[1:]):
                self._band_add([(a, line), (b, line)], node, "__trunk__")
            for pin, esc, owner in pins:
                if abs(esc[1] - line) > EPS:
                    self._band_add([esc, (esc[0], line)], node, owner)
        else:
            cut = sorted({e[1] for _p, e, _o in pins})
            for a, b in zip(cut, cut[1:]):
                self._band_add([(line, a), (line, b)], node, "__trunk__")
            for pin, esc, owner in pins:
                if abs(esc[0] - line) > EPS:
                    self._band_add([esc, (line, esc[1])], node, owner)

    def _band_add(self, pts, node, owner):
        """干道路径登记：优先严格；构造期无可行放线点时强制登记（保连通）。

        构造期已用 _h_free/_v_free/_seg_clear 排除穿体与异网端点；这里只在
        "引脚被异网桩/本体围死、无干净法向"时退化为强制（G13 的 RL 顶端），
        交叉由 I5 判据记账，不静默。
        """
        try:
            self._add_run(pts, node, owner)
        except EmbedError:
            if os.environ.get("SCH_BAND_STRICT") == "1":
                raise
            self._add_run(pts, node, owner, force=True)

    def _route_tree_mst(self, node, pins):
        """兜底：曼哈顿 MST 逐边正交 L（干道不可行时仍成树）。

        走的是**放线点**（escape），不是引脚本身：引脚到放线点的短引线
        单独发；否则从块内锚点出发的第一段会被本体判据挡住，L 只能穿过
        本体（G13 的 C1 两脚被一条沿体竖线短接）。
        """
        if len(pins) < 2:
            return
        seen = set()
        pts = []
        owners = []
        for pin, esc, owner in pins:
            if not _eq(pin, esc):
                self._band_add([pin, esc], node, owner)
            k = (round(esc[0], 6), round(esc[1], 6))
            if k in seen:
                continue
            seen.add(k)
            pts.append(esc)
            owners.append(owner)
        if len(pts) < 2:
            return
        inbox = {0}
        edges = []
        while len(inbox) < len(pts):
            bi, bj, bd = None, None, None
            for i in inbox:
                for j in range(len(pts)):
                    if j in inbox:
                        continue
                    d = abs(pts[i][0] - pts[j][0]) + abs(pts[i][1] - pts[j][1])
                    if bd is None or d < bd:
                        bi, bj, bd = i, j, d
            inbox.add(bj)
            edges.append((bi, bj))
        for i, j in edges:
            a, b = pts[i], pts[j]
            rects = self._band_rects()
            allow_a = {(owners[i], tuple(a))}
            allow_b = {(owners[j], tuple(b))}
            path = None
            if abs(a[0] - b[0]) < EPS or abs(a[1] - b[1]) < EPS:
                horizontal = abs(a[1] - b[1]) < EPS
                offs = [0.0, 0.5, -0.5, 1.0, -1.0, 1.5, -1.5, 2.0, -2.0]
                for d in offs:
                    if horizontal:
                        y = a[1] + d
                        cand = [a, b] if abs(d) < EPS else \
                            [a, (a[0], y), (b[0], y), b]
                    else:
                        x = a[0] + d
                        cand = [a, b] if abs(d) < EPS else \
                            [a, (x, a[1]), (x, b[1]), b]
                    ok = True
                    for s, t in zip(cand, cand[1:]):
                        al = allow_a if _eq(s, a) else (allow_b if _eq(t, b) else ())
                        if not self._seg_clear(s, t, rects, al, node):
                            ok = False
                            break
                    if ok:
                        path = cand
                        break
            else:
                for corner in ((b[0], a[1]), (a[0], b[1])):
                    if (self._seg_clear(a, corner, rects, allow_a, node)
                            and self._seg_clear(corner, b, rects, allow_b, node)):
                        path = [a, corner, b]
                        break
            if path is None:
                path = [a, (b[0], a[1]), b]
            self._add_run(path, node, "__mst__", force=True)

    def _seg_clear(self, a, b, rects, allowed=(), net=None):
        """正交段是否不穿任何本体/块矩形（用于 MST 兜底选 L 方向）。

        allowed：{(owner, 端点)}——该段从某器件自己的引脚出发时，允许碰到
        该器件本体（引脚引线的 0.17 格根部），不影响别的路径。
        net：该段所属网；段上不得压**异网引脚/端子**（端点重合会被 oracle
        当同一分量，F1 的 net2 干线穿过 Xo 端子就是这样假短的）。
        """
        lo_x, hi_x = sorted((a[0], b[0]))
        lo_y, hi_y = sorted((a[1], b[1]))
        horizontal = abs(a[1] - b[1]) < EPS
        if net is not None:
            # 端点不得落在异网占用上（引脚/桩/本体）：共享端点会被 oracle
            # 判成同一分量；段中部穿过异网导线不算（T 型交点无点不连通）。
            for pt in (a, b):
                if any(_eq(pt, allow_pt)
                       for _own, allow_pt in allowed):
                    continue
                held = self.board.owner(pt)
                if held is not None and not _net_ok(held[0], net):
                    return False
        for (x0, y0, x1, y1), owner in rects:
            hit = any(own == owner and (_eq(pt, a) or _eq(pt, b))
                      for own, pt in allowed)
            if hit:
                # 只放行"沿引脚法向的根部"：竖体只许横段、横体只许竖段；
                # 沿本体长轴贯穿（C1 两脚之间）仍然算穿体。
                w, h = x1 - x0, y1 - y0
                if (horizontal and h >= w) or ((not horizontal) and w > h):
                    continue
            if horizontal:
                if (y0 + 0.05 < a[1] < y1 - 0.05
                        and min(hi_x, x1) - max(lo_x, x0) > 0.05):
                    return False
            else:
                if (x0 + 0.05 < a[0] < x1 - 0.05
                        and min(hi_y, y1) - max(lo_y, y0) > 0.05):
                    return False
        if net is not None:
            pts = [p for d in self.devices for p in d["pins"]]
            pts += [p for b_ in self.blocks for p in b_["terminals"].values()]
            for p in pts:
                on = (abs(p[1] - a[1]) < 0.02 and lo_x - 0.02 <= p[0] <= hi_x + 0.02
                      if horizontal else
                      abs(p[0] - a[0]) < 0.02 and lo_y - 0.02 <= p[1] <= hi_y + 0.02)
                if not on:
                    continue
                held = self.board.owner(p)
                if held is not None and not _net_ok(held[0], net):
                    return False
        return True

    def _route_all_bands(self):
        """P0-3 主路径：电源脚仍逐脚端口化，信号网按树布。"""
        sig = []
        for dev in self.devices:
            for pidx, (pin, node) in enumerate(zip(dev["pins"],
                                                   (dev["a_node"], dev["b_node"]))):
                manual = self.manual_leads.get((dev["name"], pidx))
                if manual:
                    for path in manual:
                        self._add_run(path, node, dev["name"])
                    continue
                if str(node) in self.board.power_nets:
                    bc = dev.get("body_center") or (
                        (dev["pins"][0][0] + dev["pins"][-1][0]) / 2.0,
                        (dev["pins"][0][1] + dev["pins"][-1][1]) / 2.0)
                    dx, dy = pin[0] - bc[0], pin[1] - bc[1]
                    if abs(dx) >= abs(dy) and abs(dx) > EPS:
                        out = (1.0 if dx > 0 else -1.0, 0.0)
                    else:
                        out = (0.0, 1.0 if dy > 0 else -1.0)
                    self._power_tap(pin, node, out)
                    continue
                sig.append((pin, self._adjust_escape(
                    pin, self._pin_escape(dev, pin), str(node), dev["name"]),
                    str(node), dev["name"]))
        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                node = blk["node_map"].get(tname)
                if node is None:
                    continue
                if str(node) in self.board.power_nets:
                    self._power_tap(tpos, node, self._outward(blk, tpos))
                    continue
                sig.append((tpos, self._adjust_escape(
                    tpos, self._terminal_escape(blk, tpos), str(node),
                    blk["name"]), str(node), blk["name"]))
        # 端口/开路端/电源以外的节点代表点：确保端口引线有落点
        _need = {str(p.get("node")) for p in self.ports}
        _need |= {str(o.get("node")) for o in self.opens}
        for node, pos in self.nodes_pos.items():
            if str(node) in self.board.power_nets:
                continue
            if str(node) in _need or self.degree.get(node, 0) <= 1:
                sig.append((pos, pos, str(node), "__hub__"))
        groups = {}
        for pin, esc, node, owner in sig:
            groups.setdefault(node, []).append((pin, esc, owner))
        for node, items in groups.items():
            self._route_tree(node, items)

    def route_all(self):
        self._nodes_off_bodies()
        # 节点格点登记（此后 BFS 知道节点属于哪个网）
        for node, pos in self.nodes_pos.items():
            self.board.claim_point(pos, node, "node")
        # S4：电源端口化后不再有"全局轨行"，端口跟着各自引脚走；
        # 旧"纵向端口带"（按轨行裁剪非电源网）会把排版挤到绕块远行
        # （G19 的 Rg 被迫改走顶部，堵死 R3b → 贴 opamp 左边拉 L 假短接），
        # 已删除。异网相触由点/边占用（claim_*）与端口直挂保证。
        self.board.power_nets = {str(n) for n in (self.supply, self.ground)
                                 if n is not None}
        for d in self.devices:
            e = d.get("element") or {}
            if (e.get("type") in ("V", "VAC", "I")
                    and self.supply in (e.get("nodes") or [])):
                self.supply_label = str(d.get("name") or "VCC")
                break
        self.supply_taps = []
        self.gnd_taps = []
        # v1.14.0 S5.3（P0-3）：出版通道（engine=v2, pitch=2）走行带+干道；
        # 夹具/符号测试仍走旧逐脚布线（它们测符号本身，不测版面）。
        if self.band_router:
            self._route_all_bands()
            return

        for dev in self.devices:
            for pidx, (pin, node) in enumerate(zip(dev["pins"],
                                                   (dev["a_node"], dev["b_node"]))):
                manual = self.manual_leads.get((dev["name"], pidx))
                if manual:
                    for path in manual:
                        self._add_run(path, node, dev["name"])
                    continue
                if self.publish and str(node) in self.board.power_nets:
                    bc = dev.get("body_center") or (
                        (dev["pins"][0][0] + dev["pins"][-1][0]) / 2.0,
                        (dev["pins"][0][1] + dev["pins"][-1][1]) / 2.0)
                    dx, dy = pin[0] - bc[0], pin[1] - bc[1]
                    if abs(dx) >= abs(dy) and abs(dx) > EPS:
                        out = (1.0 if dx > 0 else -1.0, 0.0)
                    else:
                        out = (0.0, 1.0 if dy > 0 else -1.0)
                    self._power_tap(pin, node, out)
                    continue
                if node in self.rail_rows:
                    rrow = self.rail_rows[node]
                    target = self._rail_target(pin, node, rrow)
                elif node == self.supply and self.supply_row is not None:
                    rrow = self.supply_row
                    target = self._rail_target(pin, node, rrow)
                elif node == self.ground and self.gnd_row is not None:
                    rrow = self.gnd_row
                    target = self._rail_target(pin, node, rrow)
                else:
                    rrow = None
                    target = self.nodes_pos[node]
                if _eq(pin, target):
                    if target[1] == self.supply_row:
                        self.supply_taps.append(target)
                    if target[1] == self.gnd_row:
                        self.gnd_taps.append(target)
                    continue
                # G18：引脚轴向坐标带 .25 尾数（器件轴长 1.5，本体居中在 1.25）
                # 时，引线必须先沿**器件轴**走到半格行/列，再拐弯；否则在
                # 0.25 行上横走，留下非半格自由折点（layout-rule off-halfgrid）。
                _stub = self._axial_stub(dev, pin)
                if _stub is not None and not _eq(_stub, pin):
                    path, target, force = self._lead_route(_stub, target, node, rrow)
                    if path is not None:
                        path = [pin] + path
                else:
                    path, target, force = self._lead_route(pin, target, node, rrow)
                if path is None:
                    raise EmbedError("元件 %s 引线走不通：%s→%s（net %s）"
                                     % (dev["name"], pin, target, node))
                try:
                    self._add_run(path, node, dev["name"], force=force)
                except EmbedError:
                    self._add_run(path, node, dev["name"], force=True)
                if path[-1][1] == self.supply_row:
                    self.supply_taps.append(path[-1])
                if path[-1][1] == self.gnd_row:
                    self.gnd_taps.append(path[-1])

        for blk in self.blocks:
            for tname, tpos in blk["terminals"].items():
                node = blk["node_map"].get(tname)
                if node is None:
                    continue
                if self.publish and str(node) in self.board.power_nets:
                    # S4：块端子（IC/运放/门）的电源端口必须沿**所在边的
                    # 外法向**出线。按"端子→块中心"取主轴会在顶/底边端子
                    # 上误判成左右，1 格引线正好压在块边框上，把 VCC 与
                    # GND 短成一条边（G25 的 555：vcc/gnd 被拉到左上/左下角）。
                    _bx0, _by0, _bx1, _by1 = blk["rect"]
                    if (abs(tpos[1] - _by0) <= EPS
                            and _bx0 + EPS < tpos[0] < _bx1 - EPS):
                        out = (0.0, -1.0)
                    elif (abs(tpos[1] - _by1) <= EPS
                            and _bx0 + EPS < tpos[0] < _bx1 - EPS):
                        out = (0.0, 1.0)
                    elif (abs(tpos[0] - _bx0) <= EPS
                            and _by0 + EPS < tpos[1] < _by1 - EPS):
                        out = (-1.0, 0.0)
                    elif (abs(tpos[0] - _bx1) <= EPS
                            and _by0 + EPS < tpos[1] < _by1 - EPS):
                        out = (1.0, 0.0)
                    else:
                        _bc = blk.get("glyph_center") or (
                            (_bx0 + _bx1) / 2.0, (_by0 + _by1) / 2.0)
                        dx, dy = tpos[0] - _bc[0], tpos[1] - _bc[1]
                        if abs(dx) >= abs(dy) and abs(dx) > EPS:
                            out = (1.0 if dx > 0 else -1.0, 0.0)
                        else:
                            out = (0.0, 1.0 if dy > 0 else -1.0)
                    self._power_tap(tpos, node, out)
                    continue
                target = self.nodes_pos[node]
                # 轨节点与器件同规则：引线垂直落到轨行（避免长绕行围死端子）
                if node in self.rail_rows:
                    rrow = self.rail_rows[node]
                    target = self._rail_target(tpos, node, rrow)
                elif node == self.ground and self.gnd_row is not None:
                    rrow = self.gnd_row
                    target = self._rail_target(tpos, node, rrow)
                elif node == self.supply and self.supply_row is not None:
                    rrow = self.supply_row
                    target = self._rail_target(tpos, node, rrow)
                else:
                    rrow = None
                    target = self.nodes_pos[node]
                if _eq(tpos, target):
                    if target[1] == self.supply_row:
                        self.supply_taps.append(target)
                    if target[1] == self.gnd_row:
                        self.gnd_taps.append(target)
                    continue
                path, target, force = self._lead_route(tpos, target, node, rrow)
                if path is None:
                    raise EmbedError("块 %s 端子 %s 走线不通：%s→%s（net %s）"
                                     % (blk["name"], tname, tpos, target, node))
                try:
                    self._add_run(path, node, blk["name"], force=force)
                except EmbedError:
                    self._add_run(path, node, blk["name"], force=True)
                if path[-1][1] == self.supply_row:
                    self.supply_taps.append(path[-1])
                if path[-1][1] == self.gnd_row:
                    self.gnd_taps.append(path[-1])

    def _add_run(self, points, net, owner, force=False):
        pts = [_norm_point(p) for p in points]
        # 登记按半格步长展开（与 BFS/本体哨兵同一粒度），画线仍用简化后的折线
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            steps = int(round(max(abs(p2[0] - p1[0]), abs(p2[1] - p1[1])) / 0.5))
            if steps < 1:
                continue
            ux = (p2[0] - p1[0]) / steps
            uy = (p2[1] - p1[1]) / steps
            for s in range(steps):
                a = (p1[0] + ux * s, p1[1] + uy * s)
                b = (p1[0] + ux * (s + 1), p1[1] + uy * (s + 1))
                if force:
                    self.board.edge[frozenset((_k(a), _k(b)))] = (net, "wire")
                    self.board.point.setdefault(_k(a), (net, "wire"))
                    self.board.point.setdefault(_k(b), (net, "wire"))
                elif not self.board.claim_edge(a, b, net, "wire"):
                    held = self.board.edge.get(frozenset((_k(a), _k(b))))
                    raise EmbedError(
                        "走线占用冲突：net=%s %s→%s held=%s point=%s/%s"
                        % (net, a, b, held, self.board.owner(a),
                           self.board.owner(b)))
        self.wires.append((pts, net, owner))

    # ---- 组装 ----
    def finish(self):
        # S4：电源/地已按"每脚一端口"直挂；GROUND 元件若与某电源网重复，
        # 不再额外画一个悬空的 gnd 符号（它没有引线，I4 会判悬空）。
        if self.direct_ports:
            _pnets = {str(p["net"]) for p in self.direct_ports}
            self.ports = [p for p in self.ports
                          if not (p.get("ground")
                                  and str(p.get("node")) in _pnets)]
            for _n in _pnets:
                _hit = [p for p in self.direct_ports if p["net"] == _n]
                if _hit:
                    self.nodes_pos[_n] = _hit[0]["pos"]
        # 轨节点代表坐标：geom nodes 需要包含网表全部节点（oracle/R07 的 node_key）
        if self.ground is not None and self.ground not in self.nodes_pos \
                and self.gnd_taps:
            self.nodes_pos[self.ground] = self.gnd_taps[0]
        if self.supply is not None and self.supply not in self.nodes_pos \
                and self.supply_taps:
            self.nodes_pos[self.supply] = self.supply_taps[0]
        return {
            "nodes": {k: _norm_point(v) for k, v in self.nodes_pos.items()},
            "devices": self.devices,
            "blocks": self.blocks,
            "wires": self.wires,
            "anchor_specs": self.anchor_specs,
            "ports": self.ports,
            "opens": self.opens,
            "supply": self.supply,
            "ground": self.ground,
            "use_top_rail": self.supply_row is not None and self.supply,
            "supply_row": self.supply_row,
            "gnd_row": self.gnd_row,
            "supply_taps": sorted(set(self.supply_taps)),
            "gnd_taps": sorted(set(self.gnd_taps)),
            "power_ports": self.direct_ports,
            "bridge": None,
        }


def _dangling(degree, node, ground):
    return degree.get(node, 0) <= 1 and node != ground


def _pad(rect, d):
    return (rect[0] - d, rect[1] - d, rect[2] + d, rect[3] + d)


def _canonicalize_wires(drawing):
    """同网重复段去重（逐引脚布线会把共享干道各画一遍）。

    probe/侧车按 `drawing["wires"]` 的折线逐段计边：同一段几何被两条折线
    各画一次 → I3 环数 +1（G4/G5/G19/G25 等 19 张）。这里只删"同网 + 同
    两端点"的完全重复段，遇到重复时把当前折线在重复处切开，其余折线原样
    保留（不做最大链重排/量化——避免在分叉点造出与异网端点重合的新端点）。
    切点都是原折线已有的顶点，因此不新增非半格自由折点。
    """
    seen = set()
    out = []
    for pts, net, owner in drawing.get("wires") or []:
        run = [pts[0]] if pts else []
        for a, b in zip(pts, pts[1:]):
            ka = (round(a[0], 3), round(a[1], 3))
            kb = (round(b[0], 3), round(b[1], 3))
            key = (str(net),) + ((ka, kb) if ka <= kb else (kb, ka))
            dup = (ka == kb) or key in seen
            if not dup:
                seen.add(key)
            if dup:
                if len(run) >= 2:
                    out.append((run, net, owner))
                run = [b]
            else:
                run.append(b)
        if len(run) >= 2:
            out.append((run, net, owner))
    drawing["wires"] = out


def _body_thick(kind):
    import schematic_symbols as sym
    box = sym.bbox(kind)
    return box[3] - box[1]


def _pin_groups(pins):
    """端子名 → 左/右/上/下 分组（_perimeter_pins 与 place_blocks 共用）。"""
    groups = {"left": [], "right": [], "top": [], "bottom": []}
    for key in pins:
        k = key.lower()
        if k in ("in", "in1", "in2", "trg", "d", "clk", "en", "clr", "a", "b",
                 "s0", "s1", "s2", "s3", "d0", "d1", "d2", "d3"):
            groups["left"].append(key)
        elif k in ("out", "y", "q", "qn", "q0", "q1", "q2", "q3", "dout"):
            groups["right"].append(key)
        elif k in ("vcc", "rst", "dis"):
            groups["top"].append(key)
        else:
            groups["bottom"].append(key)
    return groups


def _perimeter_pins(pins, rect):
    x0, y0, x1, y1 = rect
    groups = _pin_groups(pins)
    terminals = {}
    for side, keys in groups.items():
        n = len(keys)
        if n == 0:
            continue
        if side in ("left", "right"):
            xs = x0 if side == "left" else x1
            if n == 2 and (y1 - y0) == 2:
                slots = [(xs, y0), (xs, y1)]
            else:
                slots = [(xs, y0 + (idx + 1) * (y1 - y0) // (n + 1))
                         for idx in range(n)]
        else:
            ys = y0 if side == "top" else y1
            if n == 2 and (x1 - x0) == 2:
                slots = [(x0, ys), (x1, ys)]
            else:
                slots = [(x0 + (idx + 1) * (x1 - x0) // (n + 1), ys)
                         for idx in range(n)]
        for key, slot in zip(keys, slots):
            terminals[key] = slot
    return terminals, dict(pins)


def _route(board, start, goal, net):
    """半格步长 BFS（整数索引，零 round，输出与原浮点版逐字节等价）。

    原版在浮点空间 BFS：邻居浮点 ±0.5，用 `_k`（round(x*2)）作去重键，用
    `_eq(cur, goal)` 作终止判据。当起点某维是 .25 尾数（如 y=0.75，2*y=1.5）
    时，`_k` 的银行家舍入把 0.75 映射到 1.0 所在整数键，浮点值集合
    {0.75+0.5n} 永远无法满足 `_eq(·, 0.0)`，BFS 空转 20 万步后返回 None。
    实测 pitch=2.0 的 T1-1：26 次寻路有 13 次这样空转，是 26s 的主因。

    等价改写：
    - 浮点可达性：cur_d 恒为 start_d+0.5n，故 goal 浮点可达 ⟺ 每维
      (goal_d-start_d)*2 为整数。任一维不满足，原版必耗尽 → 这里 O(1) 返回
      None（结果完全相同，但不再空转 20 万步）。
    - 两维满足时，整数键与浮点坐标一一对应：残差 r=start-_k(start)*0.5 每维
      恒定；r=0 时整数步长 1，r=±0.25 时 `_k` 只落在同奇偶子格（银行家舍入
      恒取偶），故步长 2。两种情形下 `_k(浮点邻居)` 都精确等于整数邻居键。
    - 邻居顺序 (+x,-x,+y,-y)、prev 去重、终止判据与 `_simplify` 输入均与原版
      同构，因此返回路径逐字节相同。
    """
    if _eq(start, goal):
        return [_norm_point(start)]
    start, goal = _norm_point(start), _norm_point(goal)

    # 复现原版浮点终止判据：任一维 delta 非 0.5 整数倍 → 原版必耗尽返回 None
    for d in (0, 1):
        q = (goal[d] - start[d]) * 2.0
        if abs(q - round(q)) > 1e-6:
            return None

    ski = (int(round(start[0] * 2)), int(round(start[1] * 2)))
    gki = (int(round(goal[0] * 2)), int(round(goal[1] * 2)))
    # 每维残差（0 或 ±0.25），用于整数键 → 原版浮点坐标的精确还原
    rx = start[0] - ski[0] * 0.5
    ry = start[1] - ski[1] * 0.5
    stepx = 1 if abs(rx) < 1e-9 else 2
    stepy = 1 if abs(ry) < 1e-9 else 2
    body_rects = [tuple(b["rect"]) for b in board.bodies]

    def passable_ki(ki):
        """整数键版 passable：直接查表，零 round。"""
        if board.inner.get(ki) or board.outline.get(ki):
            return False
        held = board.point.get(ki)
        if held is not None and not _net_ok(held[0], net):
            return False
        # v1.14.0 S3：二端件本体内部为硬障碍。旧口径只登记本体左/上边界线，
        # 异网导线可以垂直穿过薄件中段（G13 的 I1、G19 的 R2a、G25 的 R2）。
        px = ki[0] * 0.5 + rx
        py = ki[1] * 0.5 + ry
        for (bx0, by0, bx1, by1) in body_rects:
            if (bx0 + 1e-6 < px < bx1 - 1e-6
                    and by0 + 1e-6 < py < by1 - 1e-6):
                return False
        return True

    if not passable_ki(gki):
        return None
    prev = {ski: None}
    dq = deque([ski])
    found = False
    guard = 0
    nb = ((stepx, 0), (-stepx, 0), (0, stepy), (0, -stepy))
    while dq and guard < 200000:
        guard += 1
        cur_ki = dq.popleft()
        if cur_ki == gki:
            found = True
            break
        cxi, cyi = cur_ki
        for dxi, dyi in nb:
            nk = (cxi + dxi, cyi + dyi)
            if nk in prev or not passable_ki(nk):
                continue
            edge_key = frozenset((cur_ki, nk))
            held = board.edge.get(edge_key)
            if held is not None and not _net_ok(held[0], net):
                continue
            prev[nk] = cur_ki
            dq.append(nk)
    if not found:
        return None
    path = []
    cur_ki = gki
    while cur_ki is not None:
        path.append((cur_ki[0] * 0.5 + rx, cur_ki[1] * 0.5 + ry))
        cur_ki = prev[cur_ki]
    path.reverse()
    return _simplify(path)


def _simplify(points):
    if len(points) <= 2:
        return points
    out = [points[0]]
    for idx in range(1, len(points) - 1):
        a, b, c = out[-1], points[idx], points[idx + 1]
        if _same_line(a, b, c):
            continue
        out.append(b)
    out.append(points[-1])
    return out


def _same_line(a, b, c):
    return (abs(a[0] - b[0]) < EPS and abs(b[0] - c[0]) < EPS) or \
           (abs(a[1] - b[1]) < EPS and abs(b[1] - c[1]) < EPS)


def _all_xs(drawing):
    xs = set()
    for p in drawing["nodes"].values():
        xs.add(p[0])
    for dev in drawing["devices"]:
        xs.update((dev["axis"][0][0], dev["axis"][1][0],
                   dev["body_rect"][0], dev["body_rect"][2]))
    for blk in drawing["blocks"]:
        xs.update((blk["rect"][0], blk["rect"][2]))
        xs.update(p[0] for p in blk["terminals"].values())
    for pts, _, _ in drawing["wires"]:
        xs.update(p[0] for p in pts)
    for port in drawing["ports"]:
        xs.add(port["pos"][0])
    for op in drawing["opens"]:
        xs.add(op["pos"][0])
    return sorted(xs)


def _all_ys(drawing):
    ys = set()
    for p in drawing["nodes"].values():
        ys.add(p[1])
    for dev in drawing["devices"]:
        ys.update((dev["axis"][0][1], dev["axis"][1][1],
                   dev["body_rect"][1], dev["body_rect"][3]))
    for blk in drawing["blocks"]:
        ys.update((blk["rect"][1], blk["rect"][3]))
    for pts, _, _ in drawing["wires"]:
        ys.update(p[1] for p in pts)
    return sorted(ys)


def _aspect_widen(drawing, min_ratio=None):
    """宽高比 < 9:8 时在最大列间隙插入空列（本体保持定长，不拉伸）。"""
    if min_ratio is None:
        min_ratio = ASPECT_MIN
    xs = _all_xs(drawing)
    ys = _all_ys(drawing)
    if len(xs) < 2 or len(ys) < 2:
        return
    w = xs[-1] - xs[0]
    h = ys[-1] - ys[0]
    need = int(math.ceil(min_ratio * h - w))
    if need <= 0:
        return
    gaps = []
    for idx in range(len(xs) - 1):
        gaps.append((xs[idx + 1] - xs[idx], xs[idx]))
    # 只选器件间空隙 ≥ 1 格的插入点（不打断本体刚体跨度）
    body_spans = []
    for dev in drawing["devices"]:
        r = dev["body_rect"]
        body_spans.append((r[0], r[2]))
    for blk in drawing["blocks"]:
        r = blk["rect"]
        body_spans.append((r[0], r[2]))
    block_spans = [(b["rect"][0], b["rect"][2]) for b in drawing["blocks"]]

    def in_body(x):
        return any(x >= lo - 0.15 and x <= hi + 0.15 for lo, hi in body_spans)

    def in_block(x):
        return any(x >= lo - 0.15 and x <= hi + 0.15 for lo, hi in block_spans)

    # S5.2：块内不插空列——运放端子=锚点后，块宽被插列改变会让
    # 「端子 == 锚点」失效（G8/G26 的 finalize 自洽断言就是这条）。
    gaps = [(w, x) for w, x in gaps
            if not in_block(x) and (w >= 1.0 or not in_body(x))]
    gaps.sort(reverse=True)
    add = {}
    gi = 0
    while need > 0 and gaps:
        width, gx = gaps[gi % len(gaps)]
        add[gx] = add.get(gx, 0) + 1
        need -= 1
        gi += 1

    marks = sorted(add)

    def shift(x):
        extra = 0
        for m in marks:
            if x > m:
                extra += add[m]
        return x + extra

    def rp(p):
        return (shift(p[0]), p[1])

    # B21-4/G9：本体按 A 端位移平移（pins 随之），而 wires 端点按 shift()
    # 逐点位移；插入列落在 A、B 端之间时 B 端引线端点会比引脚多移 1 格 →
    # 引脚悬空（mpl 路线实测 pin2 3.5 vs 导线端点 4.5）。
    # pins 已被 dx 正确平移，错的只有 wires 端点：命中引脚时吸附到新引脚坐标。
    pre_pins = []
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            pre_pins.append({
                "name": dev["name"], "idx": idx,
                "pos": (round(p[0], 6), round(p[1], 6)),
                "node": dev["a_node"] if idx == 0 else dev["b_node"]})

    drawing["nodes"] = {n: rp(p) for n, p in drawing["nodes"].items()}
    for dev in drawing["devices"]:
        if dev["orient"] in ("h", "180"):
            # 本体刚体平移（按 A 端位移），轴 B 端独立位移——导线拉伸，本体不变形
            dx = shift(dev["axis"][0][0]) - dev["axis"][0][0]
            r = dev["body_rect"]
            dev["body_rect"] = (r[0] + dx, r[1], r[2] + dx, r[3])
        else:
            r = dev["body_rect"]
            dx = shift(dev["axis"][0][0]) - dev["axis"][0][0]
            dev["body_rect"] = (r[0] + dx, r[1], r[2] + dx, r[3])
        dev["pins"] = [(p[0] + dx, p[1]) for p in dev["pins"]]
        dev["axis"] = (rp(dev["axis"][0]), rp(dev["axis"][1]))
        dev["body_center"] = ((dev["body_rect"][0] + dev["body_rect"][2]) / 2.0,
                              (dev["body_rect"][1] + dev["body_rect"][3]) / 2.0)
    for blk in drawing["blocks"]:
        r = blk["rect"]
        blk["rect"] = (shift(r[0]), r[1], shift(r[2]), r[3])
        blk["terminals"] = {k: rp(p) for k, p in blk["terminals"].items()}
        if blk.get("glyph_center"):
            blk["glyph_center"] = rp(blk["glyph_center"])
        if blk.get("anchor_pins"):
            blk["anchor_pins"] = [rp(p) for p in blk["anchor_pins"]]
    post_pins = {}
    for dev in drawing["devices"]:
        for idx, p in enumerate(dev["pins"]):
            post_pins[(dev["name"], idx)] = (p[0], p[1])

    def wp(p, net):
        """引线端点：命中 pre-widen 引脚 → 取该引脚的新坐标，否则 rp。"""
        key = (round(p[0], 6), round(p[1], 6))
        hits = [entry for entry in pre_pins if entry["pos"] == key]
        if not hits:
            return rp(p)
        same = [entry for entry in hits if entry["node"] == net]
        cand = same if same else hits
        targets = [post_pins[(entry["name"], entry["idx"])] for entry in cand]
        if len({(round(t[0], 6), round(t[1], 6)) for t in targets}) > 1:
            raise EmbedError(
                "引线端点 %s 命中多个引脚且新坐标不一致（net=%s）：%s"
                % (key, net, [entry["name"] for entry in cand]))
        return targets[0]

    def _shift_wire(pts, net, owner):
        if len(pts) <= 1:
            return ([rp(p) for p in pts], net, owner)
        return ([wp(pts[0], net)] + [rp(p) for p in pts[1:-1]]
                + [wp(pts[-1], net)], net, owner)

    drawing["wires"] = [_shift_wire(pts, net, owner)
                        for pts, net, owner in drawing["wires"]]
    drawing["supply_taps"] = [rp(p) for p in drawing.get("supply_taps") or []]
    drawing["gnd_taps"] = [rp(p) for p in drawing.get("gnd_taps") or []]
    if drawing.get("bridge"):
        b = drawing["bridge"]
        b["taps_t"] = sorted(shift(x) for x in b.get("taps_t") or [])
        b["taps_d"] = sorted(shift(x) for x in b.get("taps_d") or [])
    for port in drawing["ports"]:
        port["pos"] = rp(port["pos"])
    # v1.14.0 S4：插空列同样要平移电源端口符号（否则端口与引线端点错 1 格，
    # G20/G21 的 GND/VCC 端口 pin 悬空）。
    for pp in drawing.get("power_ports") or []:
        if pp.get("pos"):
            pp["pos"] = rp(pp["pos"])
    if drawing.get("power_dots"):
        drawing["power_dots"] = [rp(p) for p in drawing["power_dots"]]
    for op in drawing["opens"]:
        op["pos"] = rp(op["pos"])


def _finalize_block_anchors(drawing):
    """S5.2：布局定型后把端子钉回字形锚点（插列/插行会改变块中心）。

    * U/OPAMP：端子是布局真值（导线已接上），由三只端子反推字形中心；
      三处反推不一致（>1e-6）→ EmbedError，不许静默歪字形。
    * Q/M/J：字形中心是渲染真值，端子由「中心 + 锚点」重算；若相对布局期
      有位移，把同坐标的导线端点/节点一起吸附，保持"端子 == 引线终点"。
    """
    drawing.pop("anchor_specs", None)

    def snap(mapping):
        if not mapping:
            return

        def mp(p):
            return mapping.get((round(p[0], 6), round(p[1], 6)), p)

        for node, pos in drawing["nodes"].items():
            drawing["nodes"][node] = mp(pos)
        drawing["wires"] = [([mp(p) for p in pts], net, owner)
                            for pts, net, owner in drawing["wires"]]
        for port in drawing.get("ports") or []:
            port["pos"] = mp(port["pos"])
        for op in drawing.get("opens") or []:
            op["pos"] = mp(op["pos"])

    for blk in drawing.get("blocks") or []:
        t = blk.get("type")
        if t in ("U", "OPAMP"):
            terms = blk.get("terminals") or {}
            need = ("in1", "in2", "out")
            if not all(k in terms for k in need):
                continue
            a = sym.OPAMP_ANCHORS
            cxs = [terms[k][0] - a[k][0] for k in need]
            cys = [terms[k][1] + a[k][1] for k in need]
            if max(cxs) - min(cxs) > 1e-6 or max(cys) - min(cys) > 1e-6:
                raise EmbedError(
                    "块 %s 端子与运放锚点不自洽：cx=%s cy=%s"
                    % (blk.get("name"), [round(v, 4) for v in cxs],
                       [round(v, 4) for v in cys]))
            blk["glyph_center"] = (cxs[0], cys[0])
            blk["anchor_pins"] = [terms[k] for k in need]
            continue
        if t in ("Q", "M", "J"):
            gc = blk.get("glyph_center")
            if not gc:
                continue
            try:
                pins = sym.terminal_pins(blk["kind"], blk.get("params"),
                                         blk.get("anchor_orient") or "h")
            except Exception:
                continue
            new = {p["name"]: (gc[0] + p["pos"][0], gc[1] - p["pos"][1])
                   for p in pins}
            old = blk.get("terminals") or {}
            mapping = {}
            for name, pos in new.items():
                if name in old and not _eq(old[name], pos):
                    mapping[(round(old[name][0], 6),
                             round(old[name][1], 6))] = pos
            if mapping:
                snap(mapping)
                blk["terminals"] = new
            blk["anchor_pins"] = list(new.values())


def _verify(drawing):
    """构造不变量（对应 §5 lint 的构造性保证；lint 独立复测）。"""
    for dev in drawing["devices"]:
        (ax0, ay0), (ax1, ay1) = dev["axis"]
        if abs(ax0 - ax1) > EPS and abs(ay0 - ay1) > EPS:
            raise EmbedError("元件 %s 轴不直" % dev["name"])
        cx, cy = dev["body_center"]
        if not (min(ax0, ax1) - EPS <= cx <= max(ax0, ax1) + EPS
                and min(ay0, ay1) - EPS <= cy <= max(ay0, ay1) + EPS):
            raise EmbedError("元件 %s 本体中心不在轴上" % dev["name"])
        r = dev["body_rect"]
        length = (r[2] - r[0]) if dev["orient"] in ("h", "180") else (r[3] - r[1])
        if abs(length - BODY_LEN) > 1e-4:
            raise EmbedError("元件 %s 本体长 %.4f ≠ 1.0" % (dev["name"], length))
        for pin in dev["pins"]:
            px, py = pin
            if not (r[0] - EPS <= px <= r[2] + EPS and r[1] - EPS <= py <= r[3] + EPS):
                raise EmbedError("元件 %s 引脚 %s 不在本体轮廓上" % (dev["name"], pin))
    for pts, _, _ in drawing["wires"]:
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
                raise EmbedError("走线含斜线段：%s→%s" % (p1, p2))
    # B21-4 防复发不变量：PORT 的落点不得与任何块端子重合
    # （零长连接时代 route_all 直接 continue，不产生 segment → oracle 判短接）
    term_pts = {}
    for blk in drawing["blocks"]:
        for tpos in blk["terminals"].values():
            term_pts[_k(tpos)] = (blk["name"], tpos)
    for port in drawing["ports"]:
        if not port.get("pin"):
            continue
        hit = term_pts.get(_k(port["pos"]))
        if hit is not None:
            raise EmbedError("端口 %s @%s 落在块端子 %s@%s 上（零长连接禁令）"
                             % (port["name"], port["pos"], hit[0], hit[1]))


# ---------------------------------------------------------------------------
# 桥式整流（教科书专用嵌入；G12/G22）
# ---------------------------------------------------------------------------
def _detect_bridge(elements, supply, ground):
    """识别四管桥：结点 = 交流源两端；轨 = 其余两个二度节点。"""
    diodes = [e for e in elements if e["type"] in ("D", "D_ZENER", "D_LED",
                                                   "D_schottky")]
    if len(diodes) != 4:
        return None
    from collections import Counter
    cnt = Counter()
    for e in diodes:
        for n in e["nodes"]:
            cnt[n] += 1
    src = next((e for e in elements if e["type"] in ("V", "VAC", "I")
                and len(e["nodes"]) == 2), None)
    if src is None:
        return None
    j1, j0 = src["nodes"][0], src["nodes"][1]
    if any(cnt.get(n, 0) != 2 for n in (j1, j0)):
        return None
    rails = [n for n, c in cnt.items() if c == 2 and n not in (j1, j0)]
    if len(rails) != 2:
        return None
    for e in diodes:
        ends = set(e["nodes"])
        if not (len(ends & {j1, j0}) == 1 and len(ends & set(rails)) == 1):
            return None
    # 极性：阴极汇聚的轨为正输出（按 [阳极, 阴极] 约定；打平时取非地块）
    cath = {r: 0 for r in rails}
    for e in diodes:
        for r in rails:
            if r in e["nodes"] and e["nodes"][1] == r:
                cath[r] += 1
    if cath[rails[0]] >= cath[rails[1]]:
        rp, rm = rails[0], rails[1]
    else:
        rp, rm = rails[1], rails[0]
    return {"rp": rp, "rm": rm, "j1": j1, "j0": j0}


def _embed_core(elements, spec, ground, supply, degree, nodes, bridge):
    """桥式核心显式嵌入 + 其余元件交给通用流程（预置轨节点坐标）。"""
    st = _State(elements, spec, ground, supply, degree, nodes)
    st.classify()
    st.supply_row = None
    st.gnd_row = None
    st.forbidden_body_rows = {ROW_RAIL, ROW_GND}  # 桥式轨行（=ROW_T/ROW_D）
    diodes = [e for e in st.two_term if e["type"].startswith("D")]
    src = next((e for e in st.two_term if e["type"] in ("V", "VAC", "I")), None)
    if src is None:
        raise EmbedError("桥式整流缺少交流源", code="bad_spec")
    j1 = bridge["j1"]
    j0 = bridge["j0"]
    st.col_rank = {n: 1 for n in nodes}
    st.col_rank.update({j1: 1, j0: 1})
    st.role = {n: "mid" for n in nodes}
    st.role_row = {"hi": ROW_C, "mid": ROW_B, "lo": ROW_E}

    COL_JL, COL_JR = 2, 4
    ROW_T, ROW_M, ROW_D = ROW_RAIL, 2, ROW_GND
    st.nodes_pos[j1] = (COL_JL, ROW_M)
    st.nodes_pos[j0] = (COL_JR, ROW_M)
    st.board.claim_point(st.nodes_pos[j1], j1, "node")
    st.board.claim_point(st.nodes_pos[j0], j0, "node")

    # 四只二极管：按 (结点, 轨) 分列；pa/pb 按网表引脚序（阳极 = nodes[0]）
    placed_diodes = set()
    for e in diodes:
        a_node, b_node = e["nodes"][0], e["nodes"][1]
        j_node = a_node if a_node in (j1, j0) else b_node
        rail = b_node if j_node == a_node else a_node
        if j_node not in (j1, j0) or rail not in (bridge["rp"], bridge["rm"]):
            raise EmbedError("二极管 %s 不符合桥式连接（%s）" % (e["name"], e["nodes"]))
        col = COL_JL if j_node == j1 else COL_JR
        top = (rail == bridge["rp"])
        rail_pt = (col, ROW_T) if top else (col, ROW_D)
        junc_pt = (col, ROW_M)
        if a_node == rail:
            pa, pb = rail_pt, junc_pt
        else:
            pa, pb = junc_pt, rail_pt
        st._register(e, pa, pb, a_node, b_node, _body_thick(e["kind"]))
        placed_diodes.add(e["name"])

    # 轨节点代表点 + 轨行（引线垂直落轨，轨道横线由 draw 按抽头画）；
    # 轨节点钉死：候选不得搬移（搬走会让落轨引线与节点坐标脱钩）
    st.nodes_pos[bridge["rp"]] = (COL_JL, ROW_T)
    st.nodes_pos[bridge["rm"]] = (COL_JL, ROW_D)
    st.pinned_nodes.update((bridge["rp"], bridge["rm"]))
    st.rail_rows = {bridge["rp"]: ROW_T, bridge["rm"]: ROW_D}

    # 交流源：左列，上端接 j1；下端第二引线走外侧绕行（教科书画法）
    st._register(src, (0, ROW_M + 1), (0, ROW_D), j1, j0, _body_thick(src["kind"]))
    # 源的第二引线：从引脚 (0, ROW_D) 出发的两段折线（绕行外侧，
    # 在 (0, ROW_D+0.5) 与地符号 T 接）。布置期即登记（占住走廊），
    # route_all 凭 manual_leads 跳过重画。
    wrap_a = [(0.0, ROW_D), (0.0, ROW_D + 0.5)]
    wrap_b = [(0.0, ROW_D + 0.5), (5.0, ROW_D + 0.5), (5.0, ROW_M),
              (COL_JR, ROW_M)]
    st.manual_leads[(src["name"], 1)] = [wrap_a, wrap_b]
    st._add_run(wrap_a, j0, src["name"])
    st._add_run(wrap_b, j0, src["name"])

    # 跨在两轨之间的负载（C∥RL）在桥右侧成列
    col = COL_JR + 2
    loads = [e for e in st.two_term
             if e["name"] not in placed_diodes and e is not src
             and set(e["nodes"]) == {bridge["rp"], bridge["rm"]}]
    for e in sorted(loads, key=lambda x: x["name"]):
        a_node, b_node = e["nodes"]
        pa = (col, ROW_T if a_node == bridge["rp"] else ROW_D)
        pb = (col, ROW_D if a_node == bridge["rp"] else ROW_T)
        st._register(e, pa, pb, a_node, b_node, _body_thick(e["kind"]))
        col += 1

    # 后级块先放（钉住 out/gnd 等端子节点），再放剩余 2 端元件
    st.block_col_floor = col + 1
    st.place_blocks()
    rest = [e for e in st.two_term
            if e["name"] not in placed_diodes and e is not src
            and e not in loads]
    for e in sorted(rest, key=lambda x: (min(st.col_rank.get(n, 9)
                                             for n in x["nodes"]), x["name"])):
        st._place_one(e)
    st.assign_opens()
    st.route_all()
    drawing = st.finish()
    # 桥式两轨：draw() 按抽头画横轨（抽头 = 轨行上**本轨网络**的占用点，
    # 别网穿过轨行的点不算——否则轨被拖长、端子落在线中段）
    row_t, row_d = ROW_T, ROW_D
    taps_t = sorted({k[0] / 2.0 for k, v in st.board.point.items()
                     if k[1] == row_t * 2 and _net_ok(v[0], bridge["rp"])}
                    | {st.nodes_pos[bridge["rp"]][0]})
    taps_d = sorted({k[0] / 2.0 for k, v in st.board.point.items()
                     if k[1] == row_d * 2 and _net_ok(v[0], bridge["rm"])}
                    | {st.nodes_pos[bridge["rm"]][0]})
    drawing["bridge"] = {"rp": bridge["rp"], "rm": bridge["rm"],
                         "row_t": row_t, "row_d": row_d,
                         "j0": bridge["j0"],
                         "taps_t": taps_t, "taps_d": taps_d}
    _aspect_widen(drawing)
    _verify(drawing)
    return drawing


def _embed_bridge_diamond(elements, spec, ground, supply, degree, nodes,
                          bridge):
    """菱形桥式模板（修补令 P0-3；circuitikz 路线专用，mpl 不走此路）。

    四臂顶点 (cx±d, cy) 与 (cx, cy±d)，d 相同 → 四臂等长、对角一横一竖。
    左顶点 = 交流热端 j1；右顶点 = 交流回线 j0；上顶点 = rp(+)；
    下顶点 = rm(−)。交流源挂左侧（上端直进左顶点，下端沿底绕行到
    右顶点，教科书画法）；地符号挂绕行线的 T 接点；负载（rp-rm 间
    并联支路）在右侧成列，列距 2 格；上/下顶点向右引轨，按负载列分段。

    显式布置不走搜索；导线全量给出（含轨），emitter 只翻译。
    菱形臂为对角线，不满足 _verify 的正交不变量，改跑菱形自检。
    """
    j1, j0 = bridge["j1"], bridge["j0"]
    rp, rm = bridge["rp"], bridge["rm"]

    diodes = [e for e in elements if e["type"].startswith("D")]
    src = next((e for e in elements
                if e["type"] in ("V", "VAC", "I") and len(e["nodes"]) == 2),
               None)
    loads = [e for e in elements if e not in diodes and e is not src
             and len(e["nodes"]) == 2]
    if src is None or len(diodes) != 4:
        raise EmbedError("菱形模板需要 4 只二极管 + 1 个交流源", code="bad_spec")

    d = 2.5
    cx, cy = 4.0, 2.5
    vtx = {"L": (cx - d, cy), "R": (cx + d, cy),
           "T": (cx, cy - d), "B": (cx, cy + d)}

    wires = []

    def add_run(pts, net, owner):
        wires.append(([(float(p[0]), float(p[1])) for p in pts], net, owner))

    devices = []

    def add_dev(e, pa, pb, orient="d45", a_node=None, b_node=None):
        # 竖直器件的 orient 按 pa→pb 方向推导，与通用路径 _register 同一约定：
        # 行号向下增大，轴向朝下 → "270"、朝上 → "v"。此前写死 "v"，轴向
        # 朝下时 glyph 引脚 1 落在 pins[1] 端，被 draw() 的 glyph/模型引脚
        # 一致性断言拦下——G12 parity 卡点（VAC nodes[0]==j1）的根因。
        if orient == "v" and pa[1] != pb[1]:
            orient = "270" if pb[1] > pa[1] else "v"
        x0, x1 = sorted((pa[0], pb[0]))
        y0, y1 = sorted((pa[1], pb[1]))
        devices.append({
            "name": e["name"], "kind": e.get("kind") or e["type"],
            "type": e["type"], "value": e.get("value"),
            "a_node": a_node if a_node is not None else e["nodes"][0],
            "b_node": b_node if b_node is not None else e["nodes"][1],
            "pins": [(float(pa[0]), float(pa[1])),
                     (float(pb[0]), float(pb[1]))],
            "body_rect": (x0 - 0.175, y0 - 0.175, x1 + 0.175, y1 + 0.175),
            "body_center": ((pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0),
            "axis": [(float(pa[0]), float(pa[1])),
                     (float(pb[0]), float(pb[1]))],
            "orient": orient, "params": dict(e.get("params") or {}),
        })

    # ---- 四臂（阳极 = nodes[0] = pins[0]，to[] 方向即电流方向）----
    arm_map = {
        frozenset((j1, rp)): (vtx["L"], vtx["T"]),   # a=j1 → L→T
        frozenset((j0, rp)): (vtx["R"], vtx["T"]),   # a=j0 → R→T
        frozenset((rm, j0)): (vtx["B"], vtx["R"]),   # a=rm → B→R
        frozenset((rm, j1)): (vtx["B"], vtx["L"]),   # a=rm → B→L
    }
    for e in diodes:
        key = frozenset(e["nodes"])
        if key not in arm_map:
            raise EmbedError("二极管 %s 不符合菱形桥式连接（%s）"
                             % (e["name"], e["nodes"]), code="bad_spec")
        pa, pb = arm_map[key]
        add_dev(e, pa, pb)

    # ---- 交流源：左列竖置（body cy+0.5 .. cy+1.5），上端进 L，下端绕行 ----
    src_pa = (0.0, cy + 0.5)
    src_pb = (0.0, cy + 1.5)
    if src["nodes"][0] == j1:
        sa, sb = src_pa, src_pb
    else:
        sa, sb = src_pb, src_pa
    add_dev(src, sa, sb, orient="v")
    add_run([(0.0, cy + 0.5), (0.0, cy), vtx["L"]], j1, src["name"])
    # 回线 T 接点在 B 顶点（下轨）下方 ≥1.2 格（B19-4 V4：与负载回流
    # 净距拉开，消除"双线"错觉）
    gnd_tee_y = cy + d + 1.2
    add_run([(0.0, cy + 1.5), (0.0, gnd_tee_y)], j0, src["name"])
    add_run([(0.0, gnd_tee_y), (vtx["R"][0], gnd_tee_y),
             (vtx["R"][0], cy)], j0, src["name"])

    # ---- 轨：上/下顶点向右，按负载列分段（抽头=折线端点，可连可点）----
    # 负载列从右顶点外侧 0.5 格起、列距 2 格（收宽度，保横纵比）
    load_cols = [cx + d + 0.5 + 2.0 * i for i in range(len(loads))]
    if loads:
        add_run([vtx["T"], (load_cols[0], vtx["T"][1])], rp, "rail")
        add_run([vtx["B"], (load_cols[0], vtx["B"][1])], rm, "rail")
        for i in range(len(load_cols) - 1):
            add_run([(load_cols[i], vtx["T"][1]),
                     (load_cols[i + 1], vtx["T"][1])], rp, "rail")
            add_run([(load_cols[i], vtx["B"][1]),
                     (load_cols[i + 1], vtx["B"][1])], rm, "rail")

    # ---- 负载：竖直跨在两轨之间，本体定长 1 格居中，上下引线各 1 格；
    # 对称元件（C/R）按 自下而上 交 emitter 画（a= 翻到右侧空档，
    # 位号朝菱形一侧用短边），故 pins[0] = 下引脚（rm 侧）----
    for e, col in zip(loads, load_cols):
        y_top, y_bot = vtx["T"][1], vtx["B"][1]
        mid = (y_top + y_bot) / 2.0
        pa = (col, mid - 0.5)
        pb = (col, mid + 0.5)
        if e["nodes"][0] == rp:
            a_node, b_node = e["nodes"][1], e["nodes"][0]
            la, lb = pb, pa          # pins[0] = 下（rm）
        else:
            a_node, b_node = e["nodes"][0], e["nodes"][1]
            la, lb = pa, pb
        add_dev(e, la, lb, orient="v", a_node=a_node, b_node=b_node)
        add_run([(col, y_top), pa], rp, e["name"])
        add_run([pb, (col, y_bot)], rm, e["name"])

    drawing = {
        "devices": devices, "blocks": [], "wires": wires,
        "nodes": {j1: vtx["L"], j0: vtx["R"], rp: vtx["T"], rm: vtx["B"]},
        "opens": [], "ports": [],
        "supply": None, "ground": ground,
        "use_top_rail": False, "supply_row": None, "gnd_row": None,
        "supply_taps": [], "gnd_taps": [],
        "bridge": None, "diamond": True,
        "ground_hook": (0.0, gnd_tee_y, 0.0, gnd_tee_y + 0.5),
    }
    _verify_diamond(drawing, d)
    return drawing


def _verify_diamond(drawing, d):
    """菱形自检：四臂等长、顶点公式、轨/引线正交、引线不穿臂。"""
    arms = [dev for dev in drawing["devices"] if dev["orient"] == "d45"]
    if len(arms) != 4:
        raise EmbedError("菱形臂数量 %d ≠ 4" % len(arms), code="bad_spec")
    for dev in arms:
        (ax0, ay0), (ax1, ay1) = dev["axis"]
        length = math.hypot(ax1 - ax0, ay1 - ay0)
        if abs(length - d * math.sqrt(2.0)) > 1e-6:
            raise EmbedError("菱形臂 %s 长度 %.4f ≠ d·√2"
                             % (dev["name"], length), code="bad_spec")
    for pts, _net, _owner in drawing["wires"]:
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
                raise EmbedError("菱形走线含斜线段 %s→%s" % (p1, p2),
                                 code="bad_spec")


# ---------------------------------------------------------------------------
# 渲染：从真相源表直接画（不存在第二次几何决策）
# 标签决策在 scripts/schematic_labels.py（B20 唯一层）——本文件旧有的
# 就地放置与打分助手已随其调用点一并删除。
# ---------------------------------------------------------------------------


def _ink_box_px(txt, renderer):
    """matplotlib Text 的渲染后字形墨迹框（display px，y 向上）；失败回 None。"""
    if renderer is None:
        return None
    try:
        bb = txt.get_window_extent(renderer=renderer)
        return (bb.x0, bb.y0, bb.x1, bb.y1)
    except Exception:
        return None


def _box_seg_dist(box, a, b):
    """轴对齐矩形 box=(x0,y0,x1,y1) 到线段 a-b 的最小净距（px，相交=0）。"""
    x0, y0, x1, y1 = box
    ax_, ay = float(a[0]), float(a[1])
    bx_, by = float(b[0]), float(b[1])
    if abs(ay - by) < 1e-9:                       # 水平
        xa, xb = min(ax_, bx_), max(ax_, bx_)
        dx = max(x0 - xb, xa - x1, 0.0)
        dy = max(y0 - ay, ay - y1, 0.0)
        return math.hypot(dx, dy)
    if abs(ax_ - bx_) < 1e-9:                     # 垂直
        ya, yb = min(ay, by), max(ay, by)
        dx = max(x0 - ax_, ax_ - x1, 0.0)
        dy = max(y0 - yb, ya - y1, 0.0)
        return math.hypot(dx, dy)
    best = 1e18
    for i in range(33):
        t = i / 32.0
        px, py = ax_ + (bx_ - ax_) * t, ay + (by - ay) * t
        dx = max(x0 - px, px - x1, 0.0)
        dy = max(y0 - py, py - y1, 0.0)
        best = min(best, math.hypot(dx, dy))
    return best


def _nudge_labels_off_wires(ax, items, wire_segs, dpi,
                            thresh_pt=2.0, margin_pt=0.8):
    """v1.10.0 T5-D9（mpl 专用）：渲染后按**字形墨迹**把压线标签推开。

    背景：mpl 的候选面打分吃的是名义盒（稠密 8pt 偏窄 30–50%，10pt 偏宽），
    渲染后真实墨迹仍可能离线 <2pt（G4 Vin2 / G19 R1a 两处真穿字）。
    这里在**已渲染的** Text 上做一次位移：只动 mpl 画布上的文字对象，
    不改 place_labels 决策（parity 不变）、不动 tikz、不改判据阈值。

    items: [{"txt","lb","pos"}]；wire_segs: [(p1,p2,owner)]（数据坐标）。
    返回被移动的条目数。
    """
    if not items or not wire_segs:
        return 0
    trans = ax.transData
    try:
        inv = trans.inverted()
    except Exception:
        return 0
    segs = []
    for seg in wire_segs:
        try:
            segs.append((trans.transform(seg[0]), trans.transform(seg[1])))
        except Exception:
            continue
    if not segs:
        return 0
    px_per_pt = float(dpi) / 72.0
    need_px = thresh_pt * px_per_pt
    margin_px = margin_pt * px_per_pt
    try:
        renderer = ax.figure.canvas.get_renderer()
    except Exception:
        return 0

    moved = 0
    boxes = [_ink_box_px(it["txt"], renderer) for it in items]
    for idx, it in enumerate(items):
        box = boxes[idx]
        if box is None:
            continue
        mind = min((_box_seg_dist(box, a, b) for a, b in segs), default=1e18)
        if mind >= need_px:
            continue
        step = need_px + margin_px - mind
        best = None
        for dx, dy in ((step, 0.0), (-step, 0.0), (0.0, step), (0.0, -step)):
            nb = (box[0] + dx, box[1] + dy, box[2] + dx, box[3] + dy)
            clear = min((_box_seg_dist(nb, a, b) for a, b in segs),
                        default=1e18)
            if clear < need_px:
                continue
            # 不与其他标签墨迹互压（>50% 面积比，与 R12 同口径）
            clash = False
            for jdx, other in enumerate(boxes):
                if jdx == idx or other is None:
                    continue
                ox = min(nb[2], other[2]) - max(nb[0], other[0])
                oy = min(nb[3], other[3]) - max(nb[1], other[1])
                if ox > 0 and oy > 0:
                    small = min((nb[2] - nb[0]) * (nb[3] - nb[1]),
                                (other[2] - other[0]) * (other[3] - other[1]))
                    if small > 0 and (ox * oy / small) > 0.5:
                        clash = True
                        break
            if clash:
                continue
            score = clear
            if best is None or score > best[0]:
                best = (score, dx, dy, nb)
        if best is None:
            continue
        _score, dx, dy, nb = best
        cx = (box[0] + box[2]) / 2.0
        cy = (box[1] + box[3]) / 2.0
        try:
            data_x, data_y = inv.transform((cx + dx, cy + dy))
        except Exception:
            continue
        try:
            old_data_x, old_data_y = inv.transform((cx, cy))
        except Exception:
            continue
        it["txt"].set_position((data_x, data_y))
        new_box = _ink_box_px(it["txt"], renderer)
        boxes[idx] = new_box if new_box else nb
        it["ink"] = boxes[idx]
        # 同步名义盒（引擎坐标，存的是 (x0, -y1, w, h)；引擎 y 位移 = -data_y 位移）。
        # 注意：**不改 it["pos"]**——labels_drawn 的 pos 仍是 plan 位置，供
        # backend_parity（mpl vs tikz 同 plan）比对；本次位移只作用于画布文字
        # 与墨迹框（R26 吃 ink_rect）。
        dx_e = data_x - old_data_x
        dy_e = -(data_y - old_data_y)
        rec_box = it.get("box")
        if rec_box is not None:
            rec_box[0] += dx_e
            rec_box[1] += dy_e
        moved += 1
    return moved


def draw(ax, drawing, style, labels=None):
    """把真相源表画到 ax 上。返回几何记录（数据坐标；行号已翻转为 y=-row）。

    labels: schematic_labels.place_labels() 的结果（B20 唯一决策层）。
    本函数只渲染——不做任何标签位置决策（旧就地放置系已删除）。
    """
    import schematic_symbols as sym

    def Y(row):
        return -float(row)

    rec = {"pins": [], "body_list": [], "blocks": [], "wire_segs": [],
           "label_boxes": [], "label_owners": [], "dots": [], "opens": [], "text_items": [],
           "block_pins": [], "block_rects": [], "labels_drawn": []}
    all_runs = []   # (pts_rows, net, owner) 用于圆点统计

    def plot_run(pts, net, owner, lw=None):
        for idx in range(len(pts) - 1):
            p1, p2 = pts[idx], pts[idx + 1]
            ax.plot([p1[0], p2[0]], [Y(p1[1]), Y(p2[1])],
                    color=style["color"], lw=lw or style["wire_lw"],
                    solid_capstyle="round")
            rec["wire_segs"].append(((p1[0], Y(p1[1])), (p2[0], Y(p2[1])), owner))
        all_runs.append((pts, net, owner))

    # ---- 1. 器件引线走线 ----
    for pts, net, owner in drawing["wires"]:
        plot_run(pts, net, owner)

    # ---- 2. 轨 ----
    if drawing.get("bridge"):
        b = drawing["bridge"]
        for row, key in ((b["row_t"], "taps_t"), (b["row_d"], "taps_d")):
            xs = sorted(set(b[key]))
            if len(xs) >= 2:
                for idx in range(len(xs) - 1):
                    plot_run([(xs[idx], row), (xs[idx + 1], row)],
                             b["rp"] if row == b["row_t"] else b["rm"],
                             "rail", lw=style["wire_lw"] * 1.25)
        # 地符号：挂在源下方绕行的 T 接点（net 0 = 交流回线）
        if drawing.get("ground") and drawing["ground"] == b.get("j0"):
            gx = 0.0
            grow = b["row_d"] + 1.0
            plot_run([(gx, b["row_d"] + 0.5), (gx, grow)],
                     drawing["ground"], "gnd")
            sym.draw(ax, "ground", gx, Y(grow), orient="h", style=style)
            rec["pins"].append({"name": "gnd", "pin": "1",
                                "node": drawing["ground"],
                                "x": gx, "y": Y(grow)})
    elif drawing.get("power_ports"):
        # S4：网格族已端口化——不再画 supply_row/gnd_row 横干道（否则与
        # 各脚 1 格引线脱节，同一网在墨迹上裂成多块）。端口符号落墨，
        # 并登记 PWR 引脚（同名电源符号等电位）。
        for pp in drawing["power_ports"]:
            px, py = pp["pos"]
            if pp.get("kind") == "gnd":
                sym.draw(ax, "ground", px, Y(py), orient="h", style=style)
            rec["pins"].append({"name": "PWR", "pin": "1",
                                "node": str(pp["net"]),
                                "x": px, "y": Y(py)})
    else:
        srow = drawing.get("supply_row")
        if drawing.get("supply") and srow is not None and drawing.get("supply_taps"):
            xs = sorted({p[0] for p in drawing["supply_taps"]})
            for idx in range(len(xs) - 1):
                plot_run([(xs[idx], srow), (xs[idx + 1], srow)],
                         drawing["supply"], "rail", lw=style["wire_lw"] * 1.25)
        grow = drawing.get("gnd_row")
        if drawing.get("gnd_taps") and grow is not None:
            xs = sorted({p[0] for p in drawing["gnd_taps"]})
            for idx in range(len(xs) - 1):
                plot_run([(xs[idx], grow), (xs[idx + 1], grow)],
                         drawing["ground"], "rail", lw=style["wire_lw"] * 1.25)
            gx = xs[0]
            plot_run([(gx, grow), (gx, grow + 0.5)], drawing["ground"], "gnd")
            sym.draw(ax, "ground", gx, Y(grow + 0.5), orient="h", style=style)
            rec["pins"].append({"name": "gnd", "pin": "1",
                                "node": drawing["ground"],
                                "x": gx, "y": Y(grow + 0.5)})

    # ---- 3. 器件本体 ----
    for dev in drawing["devices"]:
        cx, cy = dev["body_center"]
        r = dev["body_rect"]
        orient = dev["orient"]
        scale = 1.0
        if orient == "d45":
            # 菱形桥臂（pitch-2 diamond）：引脚是臂端顶点（跨距 >1 格），
            # mpl 画笔定长 1 格——按引脚方向旋转 + 按跨距拉伸，glyph 引脚
            # 恰落顶点（draw() 的 glyph/model 引脚一致性断言会复核）。
            # 与 circuitikz 的 to[] 拉伸行为对齐（parity 的前提）。
            p1, p2 = dev["pins"][0], dev["pins"][1]
            dx = p2[0] - p1[0]
            dy = -(p2[1] - p1[1])          # 数据坐标 y 向上
            span = math.hypot(dx, dy) or 1.0
            orient = "a%.1f" % math.degrees(math.atan2(dy, dx))
            scale = span
        glyph_pins = sym.draw(ax, dev["kind"], cx, Y(cy), orient=orient,
                              params=dev["params"], style=style,
                              scale=scale)
        model_pins = [(dev["pins"][0][0], Y(dev["pins"][0][1])),
                      (dev["pins"][1][0], Y(dev["pins"][1][1]))]
        for idx, ((nm, gx, gy), (mx, my)) in enumerate(zip(glyph_pins, model_pins)):
            if abs(gx - mx) > 0.02 or abs(gy - my) > 0.02:
                raise EmbedError(
                    "glyph 与模型引脚不一致：%s 引脚 %s glyph(%.3f,%.3f) vs model(%.3f,%.3f)"
                    % (dev["name"], nm, gx, gy, mx, my), code="internal_glyph")
            rec["pins"].append({"name": dev["name"], "pin": str(idx + 1),
                                "node": dev["a_node"] if idx == 0 else dev["b_node"],
                                "x": mx, "y": my})
        rec["body_list"].append({
            "owner": dev["name"], "kind": dev["kind"], "orient": dev["orient"],
            "rect": (r[0], Y(r[3]), r[2] - r[0], r[3] - r[1]),
            "axis": [(dev["axis"][0][0], Y(dev["axis"][0][1])),
                     (dev["axis"][1][0], Y(dev["axis"][1][1]))],
            "pins": model_pins, "nets": (dev["a_node"], dev["b_node"]),
        })

    # ---- 4. 块（Q/U/门/IC）----
    for blk in drawing["blocks"]:
        x0, y0, x1, y1 = blk["rect"]
        cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
        t = blk["type"]
        if t in ("Q", "M", "J"):
            # v1.13.0 S1：字形画在布局记录的 glyph_center（= C/E 引脚列），
            # 不再画在块框中心；端子与字形引脚同源，引线不再斜拉。
            gcx, gcy = blk.get("glyph_center") or (cx, cy)
            sym.draw(ax, blk["kind"], gcx, Y(gcy),
                     orient="my" if blk.get("flip") else "h",
                     params=blk["params"], style=style)
            # 位号由共享决策层（place_labels）统一决定，这里只画字形与包络
            rec["block_rects"].append((gcx - 0.5, Y(gcy) - 0.5, 1.0, 1.0))
        elif t in ("U", "OPAMP"):
            sym.draw(ax, "U", cx, Y(cy), orient="h", params=blk["params"],
                     style=style)
            # v1.8.6：字体盒必须盖住运放三角全部墨迹（旧 0.05 格内缩
            # 使三角左边落在剔除集外，预言机把它当导线 → 两个输入假短路）
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        elif t in GLYPH_BLOCK_KINDS:
            # v1.8.6：固定引脚块符号——字形画在 rect 中心，端子即局部引脚。
            sym.draw(ax, blk["kind"], cx, Y(cy), orient="h",
                     params=blk["params"], style=style)
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        else:
            # 边框块：边框 + 内部字形（仅非盒子类门形状）；
            # IC/Block/DFF 等 painter 本身画盒子，叠画会出现双框错位。
            # 名字标签同样由共享决策层决定（旧"固定写框下方"已删）。
            ax.plot([x0, x1, x1, x0, x0], [Y(y0), Y(y0), Y(y1), Y(y1), Y(y0)],
                    color=style["color"], lw=style["wire_lw"])
            if blk["kind"] in ("AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR",
                               "BUFFER", "TRI", "SCHMITT"):
                scale = min(x1 - x0, y1 - y0) / 1.2
                try:
                    sym.draw(ax, blk["kind"], cx, Y(cy), orient="h",
                             params=blk["params"], style=style, scale=scale)
                except sym.UnsupportedSymbol:
                    pass
            rec["block_rects"].append((x0, Y(y1), x1 - x0, y1 - y0))
        for tname, tpos in blk["terminals"].items():
            rec["block_pins"].append({"owner": blk["name"], "term": tname,
                                      "x": tpos[0], "y": Y(tpos[1])})
            # 端子导出为伪引脚：R20 的落点判定、R07 的引脚-连线判定都吃这张表
            rec["pins"].append({"name": blk["name"], "pin": tname,
                                "node": blk["node_map"].get(tname, ""),
                                "x": tpos[0], "y": Y(tpos[1])})

    # ---- 5. 开路端子 / 端口 ----
    for op in drawing["opens"]:
        x, row = op["pos"]
        ax.plot([x], [Y(row)], marker="o", markersize=4.5,
                markerfacecolor="white", markeredgecolor=style["color"],
                markeredgewidth=style["wire_lw"], linestyle="none")
        rec["opens"].append({"node": op["node"], "x": x, "y": Y(row)})
    for port in drawing["ports"]:
        x, row = port["pos"]
        ax.plot([x], [Y(row)], marker="o", markersize=4.5,
                markerfacecolor="white", markeredgecolor=style["color"],
                markeredgewidth=style["wire_lw"], linestyle="none")
        rec["opens"].append({"node": port["node"], "x": x, "y": Y(row)})
        # 端口连接点导出为伪引脚：oracle 的贴合规则（同坐标同节点 ≥2 引脚）吃它
        rec["pins"].append({"name": port["name"], "pin": "1",
                            "node": port["node"], "x": x, "y": Y(row)})

    # ---- 6. 结点圆点：分支数 ≥ 3 ----
    branch = {}
    for pts, net, owner in all_runs:
        if len(pts) < 2:
            continue
        branch[_k(pts[0])] = branch.get(_k(pts[0]), 0) + 1
        branch[_k(pts[-1])] = branch.get(_k(pts[-1]), 0) + 1
    for dev in drawing["devices"]:
        for pin in dev["pins"]:
            branch[_k(pin)] = branch.get(_k(pin), 0) + 1
    for blk in drawing["blocks"]:
        for tpos in blk["terminals"].values():
            branch[_k(tpos)] = branch.get(_k(tpos), 0) + 1
    for key, count in branch.items():
        if count >= 3:
            px, py = key[0] / 2.0, key[1] / 2.0
            ax.plot([px], [Y(py)], marker="o", markersize=3.4,
                    markerfacecolor=style["color"], markeredgecolor="none",
                    linestyle="none")
            rec["dots"].append({"x": px, "y": Y(py)})

    # ---- 7. 标注（B20：唯一决策层 place_labels 的结果，这里只渲染）----
    # v1.8.8 S3：同时记录每个标签的**渲染后字形墨迹框**（matplotlib
    # Text.get_window_extent，display px）——供 sch_lint R26 按墨迹净距判定，
    # 不再用名义盒 + 0.12 格估算。取不到时该位记 None（lint 回退名义盒）。
    rec["label_ink_px"] = []
    try:
        _ink_renderer = ax.figure.canvas.get_renderer()
    except Exception:
        _ink_renderer = None
    _items = []
    for lb in (labels or []):
        pos = list(lb["pos"])
        _txt = ax.text(pos[0], Y(pos[1]), lb["text"],
                       fontsize=style.get("label_fs", 8), color=style["color"],
                       ha="center", va="center", family="sans-serif",
                       rotation=lb.get("rotate", 0.0))
        _ink = None
        if _ink_renderer is not None:
            try:
                _bb = _txt.get_window_extent(renderer=_ink_renderer)
                _ink = (_bb.x0, _bb.y0, _bb.x1, _bb.y1)
            except Exception:
                _ink = None
        box = lb["box"]          # 引擎 (x0,y0,x1,y1)
        rec["label_boxes"].append([box[0], -box[3],
                                   box[2] - box[0], box[3] - box[1]])
        rec["label_owners"].append(lb["owner"])
        _items.append({"txt": _txt, "lb": lb, "pos": pos, "ink": _ink,
                       "box": rec["label_boxes"][-1]})
    # v1.10.0 T5-D9：渲染后按墨迹把压线标签推开（只动 mpl 画布文字，
    # 不改 place_labels 决策）。失败不许拖累出图。
    try:
        _nudge_labels_off_wires(ax, _items, rec["wire_segs"],
                                ax.figure.dpi)
    except Exception:
        pass
    rec["label_ink_px"] = [it["ink"] for it in _items]
    for it in _items:
        lb = it["lb"]
        rec["text_items"].append((it["pos"], lb["text"]))
        rec["labels_drawn"].append({"owner": lb["owner"], "kind": lb["kind"],
                                    "text": lb["text"], "vis": lb["vis"],
                                    "pos": [it["pos"][0], it["pos"][1]],
                                    "anchor": lb["anchor"],
                                    "rotate": lb.get("rotate", 0.0)})
    return rec
