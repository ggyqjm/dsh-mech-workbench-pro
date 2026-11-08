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


def _si_tex(s):
    """spec 参数串 → tex 片段（"10u" → "10\\mu "，其余原样）。"""
    s = str(s).strip()
    if s.endswith("u"):
        return "%s\\mu " % s[:-1]
    return s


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


# ---------------------------------------------------------------------------
# 标签引擎（B19-4 §3A/§3B）：侧别必须由避让评分决定，不许写死
# ---------------------------------------------------------------------------
EPS = 1e-6
_SYM_TYPES = {"R", "C", "L", "V", "VAC", "FUSE", "LAMP", "SW",
              "R_pot", "R_var", "C_var", "L_core"}
_FS_CM = 0.35          # 10pt 文本全高（cm）
_CHAR_W = 0.20         # CM 斜体 10pt 平均字宽（cm）
_WIDE_W = 0.30         # Ω/μ 等宽字符


def _strip_tex(s):
    """TeX 标签 → 可见字符串（估宽/匹配用）。"""
    s = (s or "").replace("$", "")
    s = s.replace("\\mathrm{", "").replace("}", "")
    s = s.replace("\\Omega", "Ω").replace("\\mu ", "μ").replace("\\,", "")
    s = s.replace("_{", "").replace("}", "")
    return s


def _label_width(text):
    vis = _strip_tex(text)
    w = 0.10
    for ch in vis:
        w += _WIDE_W if ch in "Ωμ" else _CHAR_W
    return w


def _est_box(cx, cy, text):
    """估标签盒（cm，中心定位）。"""
    w = _label_width(text)
    h = _FS_CM
    return [cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0]


def _box_pt_dist(pt, box):
    """点到盒的距离（盒内为 0）。"""
    x, y = pt
    dx = max(box[0] - x, 0.0, x - box[2])
    dy = max(box[1] - y, 0.0, y - box[3])
    return (dx * dx + dy * dy) ** 0.5


def _box_seg_dist(box, p1, p2):
    """盒到线段的最近距离（粗粒度：盒角点+中心到线段距离的最小值）。"""
    best = 1e9
    pts = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]),
           (box[0], box[3]), ((box[0] + box[2]) / 2.0,
                              (box[1] + box[3]) / 2.0)]
    for px, py in pts:
        ax, ay = p1
        bx, by = p2
        abx, aby = bx - ax, by - ay
        L2 = abx * abx + aby * aby
        if L2 < 1e-12:
            d = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
        else:
            t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / L2))
            d = ((px - ax - t * abx) ** 2 + (py - ay - t * aby) ** 2) ** 0.5
        best = min(best, d)
    return best


def _boxes_overlap(b1, b2):
    return (b1[0] < b2[2] and b2[0] < b1[2]
            and b1[1] < b2[3] and b2[1] < b1[3])


def _box_box_dist(b1, b2):
    """两盒边缘间距（相交为 0）。"""
    dx = max(b2[0] - b1[2], b1[0] - b2[2], 0.0)
    dy = max(b2[1] - b1[3], b1[1] - b2[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


class _LabelCtx(object):
    """避让上下文：导线段 / 结点圆 / 已放置标签盒（tikz cm 坐标）。

    placed 条目 = (box, text, dev)；评分可跳过 owner 自己的条目
    （全配置 best-response：上一轮实测盒先播种，各器件逐个替换）。
    """

    def __init__(self, segs, dots):
        self.segs = segs
        self.dots = dots
        self.placed = []      # (box, text, dev)

    def score(self, boxes, owner=None):
        """score = 1.0*导线距 + 2.0*结点距 + 1.5*已置标签距（越大越好）。

        评分用加 0.12cm 边距的盒（保守）：贴边/近贴即判硬伤，
        促使拥挤区进 tier-3 精确摆位。
        """
        s = 0.0
        hard = False
        others = [(b, t, d) for b, t, d in self.placed if d != owner]

        def pad(b):
            return [b[0] - 0.12, b[1] - 0.12, b[2] + 0.12, b[3] + 0.12]

        for box in boxes:
            pb = pad(box)
            d1 = min((_box_seg_dist(pb, p1, p2) for p1, p2 in self.segs),
                     default=9.9)
            d2 = min((_box_pt_dist(dp, pb) for dp in self.dots), default=9.9)
            d3 = min((_box_box_dist(pb, pad(b)) for b, _t, _d in others),
                     default=9.9)
            s += 1.0 * min(d1, 1.5) + 2.0 * min(d2, 1.5) + 1.5 * min(d3, 1.5)
            if d2 < 0.10 or d1 < 0.06 or any(_boxes_overlap(pb, pad(b))
                                             for b, _t, _d in others):
                hard = True
        return s, hard

    def place(self, boxes, text, dev):
        for box in boxes:
            self.placed.append((box, text, dev))

    def replace(self, dev, entries):
        """该器件的旧占位（含上一轮播种）整体替换为新盒。"""
        self.placed = [(b, t, d) for b, t, d in self.placed if d != dev]
        for box, text in entries:
            self.placed.append((box, text, dev))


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


def emit_tikz(drawing, spec=None, label_boxes_prev=None, legacy=None):
    """从 embed() 的 drawing dict 生成 TikZ 源码。

    label_boxes_prev: {(dev, "l"|"a"): {"box":[x0,y0,x1,y1], ...}} —— 上一遍
    编译实测的标签盒（tex cm 坐标），供侧别评分用真实盒子（B19-4 §3B）。
    legacy: {dev: "l"|"cur"|"flip"} 变异注入（先红后绿证明用）。
    """
    spec = spec or {}
    devices = drawing.get("devices", [])
    blocks = drawing.get("blocks", [])
    wires = _dedupe_wires(drawing.get("wires", []))
    nodes_pos = drawing.get("nodes", {})
    opens = drawing.get("opens", [])
    ports = drawing.get("ports", [])
    ground = drawing.get("ground")
    label_boxes_prev = label_boxes_prev or {}
    legacy = legacy or {}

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

    # ---- 结点圆点位置（≥3 支）——标签引擎与发射共用 ----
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
        for tpos in blk.get("terminals", {}).items():
            k = (round(tpos[1][0], 3), round(tpos[1][1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    dot_pts = [k for k, cnt in sorted(end_count.items()) if cnt >= 3]

    # ---- 标签避让上下文（B19-4 §3B；tikz cm 坐标）----
    ctx_segs = []
    for pts, _net, _owner in all_runs:
        for idx in range(len(pts) - 1):
            ctx_segs.append((to_tikz(pts[idx][0], pts[idx][1]),
                             to_tikz(pts[idx + 1][0], pts[idx + 1][1])))
    ctx = _LabelCtx(ctx_segs, [to_tikz(dx, dy) for dx, dy in dot_pts])
    # 全配置 best-response 播种：上一轮实测盒全部进上下文
    for (dev_name, kind_i), info_b in (label_boxes_prev or {}).items():
        ctx.placed.append((list(info_b["box"]),
                           _strip_tex(info_b.get("text") or ""), dev_name))

    # 菱形中心 = 斜置臂中点平均（外法线取向用）
    diag_mids = []
    for dev in devices:
        pp = dev["pins"]
        if len(pp) >= 2:
            dx = pp[1][0] - pp[0][0]
            dy = pp[1][1] - pp[0][1]
            if abs(dx) > EPS and abs(dy) > EPS:
                m = to_tikz((pp[0][0] + pp[1][0]) / 2.0,
                            (pp[0][1] + pp[1][1]) / 2.0)
                diag_mids.append(m)
    diamond_center = None
    if diag_mids:
        diamond_center = (sum(m[0] for m in diag_mids) / len(diag_mids),
                          sum(m[1] for m in diag_mids) / len(diag_mids))

    def _measured_box(dev_name, kind):
        return label_boxes_prev.get((dev_name, kind))

    def _arrangement_boxes(dev, p1, p2, label, val, rev):
        """给定画向（rev=反向发射）下 l/a 标签盒（tikz cm）。

        优先用实测盒（cur 排布直接用；rev 排布按本体轴镜像），
        无实测时用模型估计（内缘 = 本体边 + 0.15）。
        """
        bc = to_tikz(dev["body_center"][0], dev["body_center"][1])
        r = dev["body_rect"]
        vertical = abs(p1[0] - p2[0]) <= EPS
        # 画向由 q1/q2 顺序决定（rev 调用方已换序）；rev 仅用于实测盒镜像
        downward = vertical and p1[1] < p2[1]      # engine y 向下
        rightward = (not vertical) and p1[0] < p2[0]
        edge_r = to_tikz(r[2], 0)[0]
        edge_l = to_tikz(r[0], 0)[0]
        edge_t = to_tikz(0, r[1])[1]     # 本体上缘（tikz y 大者）
        edge_b = to_tikz(0, r[3])[1]     # 本体下缘（tikz y 小者）
        boxes = []
        for kind, text in (("l", label), ("a", val)):
            if not text:
                boxes.append(None)
                continue
            meas = _measured_box(dev["name"], kind)
            if meas and not rev:
                boxes.append(list(meas["box"]))
                continue
            if meas and rev:
                # rev 预测 = 实测盒按"最近本体边"镜像（circuitikz 锚定边，
                # 中心镜像会差 ~4pt 而漏过贴边碰撞）
                b = list(meas["box"])
                bw = b[2] - b[0]
                bh = b[3] - b[1]
                if vertical:
                    was_right = (b[0] + b[2]) / 2.0 > bc[0]
                    if was_right:
                        b = [edge_l - 0.15 - bw, b[1], edge_l - 0.15, b[3]]
                    else:
                        b = [edge_r + 0.15, b[1], edge_r + 0.15 + bw, b[3]]
                else:
                    was_above = (b[1] + b[3]) / 2.0 > bc[1]
                    if was_above:
                        b = [b[0], edge_b - 0.15 - bh, b[2], edge_b - 0.15]
                    else:
                        b = [b[0], edge_t + 0.15, b[2], edge_t + 0.15 + bh]
                boxes.append(b)
                continue
            # 模型估计：内缘 = 本体边 + 0.15，标签盒朝外侧延伸
            w = _label_width(text)
            h = _FS_CM
            if vertical:
                # downward：l 右 / a 左；upward：l 左 / a 右
                if downward:
                    boxes.append([edge_r + 0.15, bc[1] - h / 2.0,
                                  edge_r + 0.15 + w, bc[1] + h / 2.0]
                                 if kind == "l" else
                                 [edge_l - 0.15 - w, bc[1] - h / 2.0,
                                  edge_l - 0.15, bc[1] + h / 2.0])
                else:
                    boxes.append([edge_l - 0.15 - w, bc[1] - h / 2.0,
                                  edge_l - 0.15, bc[1] + h / 2.0]
                                 if kind == "l" else
                                 [edge_r + 0.15, bc[1] - h / 2.0,
                                  edge_r + 0.15 + w, bc[1] + h / 2.0])
            else:
                # rightward：l 上 / a 下；leftward：l 下 / a 上
                if rightward:
                    boxes.append([bc[0] - w / 2.0, edge_t + 0.15,
                                  bc[0] + w / 2.0, edge_t + 0.15 + h]
                                 if kind == "l" else
                                 [bc[0] - w / 2.0, edge_b - 0.15 - h,
                                  bc[0] + w / 2.0, edge_b - 0.15])
                else:
                    boxes.append([bc[0] - w / 2.0, edge_b - 0.15 - h,
                                  bc[0] + w / 2.0, edge_b - 0.15]
                                 if kind == "l" else
                                 [bc[0] - w / 2.0, edge_t + 0.15,
                                  bc[0] + w / 2.0, edge_t + 0.15 + h])
        return [b for b in boxes if b]

    def _tier3_candidates(dev, text):
        """8 候选位置（4 侧 + 4 角，内缘 = 本体边 + 0.15）。"""
        bc = to_tikz(dev["body_center"][0], dev["body_center"][1])
        r = dev["body_rect"]
        xr = to_tikz(r[2], 0)[0]
        xl = to_tikz(r[0], 0)[0]
        yt = to_tikz(0, r[1])[1]
        yb = to_tikz(0, r[3])[1]
        w = _label_width(text)
        h = _FS_CM
        cands = {
            "right": [xr + 0.15, bc[1] - h / 2.0, xr + 0.15 + w,
                      bc[1] + h / 2.0],
            "left": [xl - 0.15 - w, bc[1] - h / 2.0, xl - 0.15,
                     bc[1] + h / 2.0],
            "above": [bc[0] - w / 2.0, yt + 0.15, bc[0] + w / 2.0,
                      yt + 0.15 + h],
            "below": [bc[0] - w / 2.0, yb - 0.15 - h, bc[0] + w / 2.0,
                      yb - 0.15],
            "above-right": [xr + 0.15, yt + 0.15, xr + 0.15 + w,
                            yt + 0.15 + h],
            "above-left": [xl - 0.15 - w, yt + 0.15, xl - 0.15,
                           yt + 0.15 + h],
            "below-right": [xr + 0.15, yb - 0.15 - h, xr + 0.15 + w,
                            yb - 0.15],
            "below-left": [xl - 0.15 - w, yb - 0.15 - h, xl - 0.15,
                           yb - 0.15],
        }
        return cands

    def _three_term_label(name, bc, rect, ctrl, value2):
        """三端器件位号盒（B19-5 §2A2）：候选面按朝向四选一。

        复用 _tier3_candidates 的候选几何 + ctx.score 的同一套评分
        （同一障碍集合、同一权重、同一 0.12 保守边距），不另立一套。
        朝向由控制极（B/G/in1）相对符号中心的位置决定：
        引脚在左→左>上>下>右；在右→右>上>下>左；竖直→右>左>上>下。
        评分按 (硬伤, -分, 朝向优先级) 取最小；同分时朝向优先级破平。
        位号先定（写回 ctx），数值再避开位号选位。返回 [(box, text)]。
        """
        pseudo = {"body_center": bc, "body_rect": rect}
        if ctrl is not None and ctrl[0] < bc[0] - EPS:
            orient = "left"
        elif ctrl is not None and ctrl[0] > bc[0] + EPS:
            orient = "right"
        else:
            orient = "vert"
        order = {"left": ("left", "above", "below", "right"),
                 "right": ("right", "above", "below", "left"),
                 "vert": ("right", "left", "above", "below")}[orient]
        texts = [_tex_escape(name)] + ([value2] if value2 else [])
        entries = []
        for idx, text in enumerate(texts):
            cands = _tier3_candidates(pseudo, text)
            best = None
            for rank, fname in enumerate(order):
                box = cands[fname]
                sc, hard = ctx.score([box],
                                     owner=name if idx == 0 else None)
                cand = (hard, -sc, rank)
                if best is None or cand < best:
                    best = cand
            box = cands[order[best[2]]]
            entries.append((box, text))
            # 立即写回上下文：数值标签必须避开已定的位号（同 devices tier-3）
            ctx.replace(name, list(entries))
        return entries

    # ---- 2 端元件（标签引擎：斜置水平 \node / 侧别评分 / tier-3 兜底）----
    for dev in devices:
        kind = dev["kind"]
        name = dev["name"]
        pins = dev["pins"]
        etype = dev["type"]
        value = dev.get("value")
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
                # ---- B19-5 §2A2：三端器件位号（此前只有内部节点名）----
                if legacy.get(name) != "nodes":
                    prm = dev.get("params") or {}
                    value2 = None
                    if prm.get("W") and prm.get("L"):
                        value2 = "$W/L=%s/%s$" % (_si_tex(prm["W"]),
                                                  _si_tex(prm["L"]))
                    entries = _three_term_label(name, bc, dev["body_rect"],
                                                pins[0] if pins else None,
                                                value2)
                    for box, text in entries:
                        lines.append(
                            "  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                            % ((box[0] + box[2]) / 2.0,
                               (box[1] + box[3]) / 2.0, text))
                continue
            lines.append("  %% UNSUPPORTED: %s type=%s" % (name, etype))
            continue

        label = _tex_escape(name)
        val = _fmt_si_label(value, etype)
        diagonal = (abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS)
        mode = legacy.get(name)

        if diagonal and mode != "l":
            # ---- B19-4 §3A：斜置元件禁用 l=/a=，水平 \node 外侧 ----
            t1, t2 = to_tikz(p1[0], p1[1]), to_tikz(p2[0], p2[1])
            mid = ((t1[0] + t2[0]) / 2.0, (t1[1] + t2[1]) / 2.0)
            dvec = (t2[0] - t1[0], t2[1] - t1[1])
            dl = (dvec[0] ** 2 + dvec[1] ** 2) ** 0.5 or 1.0
            nx, ny = -dvec[1] / dl, dvec[0] / dl
            if diamond_center:
                to_c = (mid[0] - diamond_center[0], mid[1] - diamond_center[1])
                if nx * to_c[0] + ny * to_c[1] < 0:
                    nx, ny = -nx, -ny
            d_box = _est_box(mid[0] + nx * 0.55, mid[1] + ny * 0.55, label)
            v_box = None
            if val:
                v_box = _est_box(mid[0] + nx * 1.05, mid[1] + ny * 1.05, val)
            entries = [(d_box, label)]
            if v_box:
                entries.append((v_box, val))
            ctx.replace(name, entries)
            lines.append("  \\draw %s to[%s] %s;" % (PT(p1), to_type, PT(p2)))
            dpt = (mid[0] + nx * 0.55, mid[1] + ny * 0.55)
            lines.append("  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                         % (dpt[0], dpt[1], label))
            if val:
                vpt = (mid[0] + nx * 1.05, mid[1] + ny * 1.05)
                lines.append("  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                             % (vpt[0], vpt[1], val))
            continue

        # ---- 正交元件：候选编排（对称可反画向；侧别评分定）----
        symmetric = etype in _SYM_TYPES
        arrangements = [("cur", p1, p2)]
        if symmetric:
            arrangements.append(("rev", p2, p1))
        if mode == "cur":
            arrangements = [("cur", p1, p2)]
        elif mode == "flip":
            arrangements = [("rev", p2, p1)]

        scored = []
        for arr, q1, q2 in arrangements:
            boxes = _arrangement_boxes(dev, q1, q2, label, val,
                                       rev=(arr == "rev"))
            sc, hard = ctx.score(boxes, owner=name)
            scored.append((hard, -sc, arr, q1, q2, boxes))
        scored.sort()
        hard, _negsc, arr, q1, q2, boxes = scored[0]

        if hard and mode is None:
            # ---- tier-3：l=/a= 两个编排都有硬伤 → 裸 to[] + \node ----
            # 顺序放置：位号先定（替换进上下文），数值再避开位号选位
            lines.append("  \\draw %s to[%s] %s;" % (PT(p1), to_type, PT(p2)))
            entries = []
            for kind_i, text in (("l", label), ("a", val)):
                if not text:
                    continue
                cands = _tier3_candidates(dev, text)
                best = None
                # 第一个标签跳过自己的旧播种（避免与陈位自撞）；
                # 第二个标签（数值）不跳过——必须看见已定的位号
                skip_owner = (kind_i == "l")
                for cname, box in sorted(cands.items()):
                    sc, h2 = ctx.score([box],
                                       owner=name if skip_owner else None)
                    cand = (h2, -sc, cname)
                    if best is None or cand < best:
                        best = cand
                _h2, _nsc, cname = best
                box = cands[cname]
                cxm = (box[0] + box[2]) / 2.0
                cym = (box[1] + box[3]) / 2.0
                entries.append((box, text))
                # 立即替换进上下文：下一个标签（数值）必须避开位号
                ctx.replace(name, list(entries))
                lines.append("  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                             % (cxm, cym, text))
            continue

        # ---- 常规发射：按选中画向 to[l=..., a=...] ----
        texts = [label] + ([val] if val else [])
        ctx.replace(name, list(zip(boxes, texts)))
        if val:
            lines.append("  \\draw %s to[%s, l=%s, a=%s] %s;"
                         % (PT(q1), to_type, label, val, PT(q2)))
        else:
            lines.append("  \\draw %s to[%s, l=%s] %s;"
                         % (PT(q1), to_type, label, PT(q2)))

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
            # ---- B19-5 §2A2：三端器件位号必须发射——(Q1) 只是 circuitikz
            # 内部节点名，纸上看不见。候选面按朝向四选一，复用
            # _tier3_candidates + ctx.score（同一障碍集合/同一权重）。----
            if legacy.get(blk["name"]) != "nodes":
                ctrl = None
                for key in ("B", "G", "in1"):
                    if key in terminals:
                        ctrl = terminals[key]
                        break
                value2 = None
                if btype == "M":
                    params_m = blk.get("params") or {}
                    if params_m.get("W") and params_m.get("L"):
                        value2 = "$W/L=%s/%s$" % (_si_tex(params_m["W"]),
                                                  _si_tex(params_m["L"]))
                entries = _three_term_label(blk["name"], bc, rect, ctrl,
                                            value2)
                for box, text in entries:
                    lines.append(
                        "  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                        % ((box[0] + box[2]) / 2.0,
                           (box[1] + box[3]) / 2.0, text))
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
            # ---- B19-5 §3：名字只印 spec 给的（白名单在 _tex_escape；
            # 自动生成的节点名永远进不来）。摆位不再固定 anchor=east——
            # 输出端口在右缘时会把名字压到耦合电容走线上（G1/G17 实测），
            # 改用同一套候选面评分（_tier3_candidates + ctx.score）选面。----
            lab = _tex_escape(pname)
            pseudo_p = {"body_center": (x, row),
                        "body_rect": (x, row, x, row)}
            best_p = None
            for fname_p, box_p in sorted(_tier3_candidates(pseudo_p, lab)
                                         .items()):
                sc_p, hard_p = ctx.score([box_p], owner=pname)
                cand_p = (hard_p, -sc_p, fname_p)
                if best_p is None or cand_p < best_p:
                    best_p = cand_p
            box_p = _tier3_candidates(pseudo_p, lab)[best_p[2]]
            ctx.place([box_p], lab, pname)
            lines.append("  \\node[anchor=center] at (%.4f, %.4f) {%s};"
                         % ((box_p[0] + box_p[2]) / 2.0,
                            (box_p[1] + box_p[3]) / 2.0, lab))

    lines.append("\\end{circuitikz}}")
    lines.append("\\end{document}")
    return "\n".join(lines) + "\n"


def emit_from_geom_json(geom_path, spec=None):
    """从 geom.json 文件生成 TikZ。"""
    with open(geom_path, "r", encoding="utf-8") as f:
        geom = json.load(f)
    return emit_tikz(geom, spec)


def label_anchor_plan(drawing, spec=None):
    """当前排布（cur）下每个 l/a 标签的预期锚点与可见文本。

    tikz_cases 用它把 pass-A 实测盒匹配到 (dev, kind)。
    返回 [{"dev":名, "kind":"l"|"a", "text":TeX, "vis":可见串,
           "pt":(x,y) tex-cm}]。
    """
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
        return []
    x0, y0 = min(xs_all), min(ys_all)

    def to_tikz(x, y):
        return (x - x0, (y - y0) * -1.0)

    out = []
    for dev in devices:
        pp = dev["pins"]
        if len(pp) < 2 or dev["type"] not in _TO_MAP:
            continue
        p1, p2 = pp[0], pp[1]
        if abs(p1[0] - p2[0]) > EPS and abs(p1[1] - p2[1]) > EPS:
            continue  # 斜置：标签走 \node（外侧），不参与 l=/a= 匹配
        label = _tex_escape(dev["name"])
        val = _fmt_si_label(dev.get("value"), dev["type"])
        bc = to_tikz(dev["body_center"][0], dev["body_center"][1])
        r = dev["body_rect"]
        vertical = abs(p1[0] - p2[0]) <= EPS
        w_l = _label_width(label)
        w_a = _label_width(val) if val else 0
        h = _FS_CM
        edge_r = to_tikz(r[2], 0)[0]
        edge_l = to_tikz(r[0], 0)[0]
        edge_t = to_tikz(0, r[1])[1]
        edge_b = to_tikz(0, r[3])[1]
        if vertical:
            if p1[1] < p2[1]:   # 向下画：l 右 / a 左
                out.append({"dev": dev["name"], "kind": "l", "text": label,
                            "vis": _strip_tex(label),
                            "pt": (edge_r + 0.15 + w_l / 2.0, bc[1])})
                if val:
                    out.append({"dev": dev["name"], "kind": "a", "text": val,
                                "vis": _strip_tex(val),
                                "pt": (edge_l - 0.15 - w_a / 2.0, bc[1])})
            else:
                out.append({"dev": dev["name"], "kind": "l", "text": label,
                            "vis": _strip_tex(label),
                            "pt": (edge_l - 0.15 - w_l / 2.0, bc[1])})
                if val:
                    out.append({"dev": dev["name"], "kind": "a", "text": val,
                                "vis": _strip_tex(val),
                                "pt": (edge_r + 0.15 + w_a / 2.0, bc[1])})
        else:
            if p1[0] < p2[0]:   # 向右画：l 上 / a 下
                out.append({"dev": dev["name"], "kind": "l", "text": label,
                            "vis": _strip_tex(label),
                            "pt": (bc[0], edge_t + 0.15 + h / 2.0)})
                if val:
                    out.append({"dev": dev["name"], "kind": "a", "text": val,
                                "vis": _strip_tex(val),
                                "pt": (bc[0], edge_b - 0.15 - h / 2.0)})
            else:
                out.append({"dev": dev["name"], "kind": "l", "text": label,
                            "vis": _strip_tex(label),
                            "pt": (bc[0], edge_b - 0.15 - h / 2.0)})
                if val:
                    out.append({"dev": dev["name"], "kind": "a", "text": val,
                                "vis": _strip_tex(val),
                                "pt": (bc[0], edge_t + 0.15 + h / 2.0)})
    return out
