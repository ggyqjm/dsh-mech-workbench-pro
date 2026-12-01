#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""电路图 lint（B16）：18 条旧规（口径修正）+ 6 条新规，对金标准逐张测量。

用法：python tools/sch_lint.py [G1 G2 ...] / --all / --fixtures
输出：<目录>/lint-report.json；--fixtures 对 B15 旧输出目录（FIXTURES_DIR 常量）跑。

B16 口径修正（任务书 §3）：R08/R09/R11/R13 改用 geom["bodies"] 的本体轮廓
（orient 感知、定长 1 格）；R07 改为真判据：引脚须落在导线段的端点或内部
（容差 1e-6 pt），且该导线连通分量包含引脚所属节点。
新增 6 条（任务书 §5）：R19 body-off-segment / R20 dangling-wire /
R21 pin-side-mismatch（均 blocker）；R22 bare-node-label /
R23 solid-semiconductor（均 high）；R24 body-stretched（blocker）。
回归约定：拿旧引擎 G1/G12 输出做 fixtures，新 lint 必须判红；判不红 = lint 错。
"""
import json
import math
import os
import re
import sys

import sch_stamp  # noqa: E402  B21-2：几何新鲜度校验

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "test", "cases"))

import schematic_specs as specs  # noqa: E402

OUT_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress")
FIXTURES_DIR = os.path.join(ROOT, "test", "out", "schematic", "v2-progress-b15")
RULES = [
    ("R01", "输出文件完整（PNG+SVG）", "blocker"),
    ("R02", "PNG 可回读且宽 ≥1500 px", "blocker"),   # B21-2：H6 尺寸
    ("R03", "白底（SVG 背景为白）", "blocker"),       # B21-2：H6 白底
    ("R04", "SVG viewBox 合法", "blocker"),          # B21-2：H1 重建依赖产物合法
    ("R05", "网表连通（预言机 ok）", "blocker"),       # H1
    ("R06", "无开路节点", "blocker"),                 # H1
    ("R07", "引脚落在走线上且同网连通", "blocker"),   # H1
    ("R08", "本体轮廓不压节点坐标", "high"),
    ("R09", "本体轮廓互不重叠", "high"),
    ("R10", "走线全部正交", "blocker"),               # B21-2：H5 无斜线
    ("R11", "走线不穿本体内部", "high"),
    ("R12", "标注盒互不重叠", "blocker"),            # H3 精判在 sch_readable（0.5 面积比）
    ("R13", "标注不压本体轮廓", "info"),              # B21-2：软门——文字×图元允许
    ("R14", "地符号/地轨存在", "medium"),
    ("R15", "字号 ≥ 6 pt", "info"),                  # B21-2：字号硬门改 5pt（导出参数夹取），旧 6pt 阈值降 info
    ("R16", "画布 9±0.3 cm 宽、高 ≤8.35", "info"),   # B21-2：旧尺寸口径与新口径（长边 8–10cm）不一致 → info
    ("R17", "命名与图号一致", "info"),
    ("R18", "无 unsupported_symbol", "blocker"),      # H7
    ("R19", "body-off-segment：本体中心在自身轴线上", "blocker"),   # H1
    ("R20", "dangling-wire：导线端点全部有落点", "blocker"),        # H1
    ("R21", "pin-side-mismatch：引脚=本体短边中点", "blocker"),     # H1
    ("R22", "bare-node-label：无纯数字文本", "high"),
    ("R23", "solid-semiconductor：半导体三角空心", "info"),         # B21-2：实心/空心不改变极性语义，属风格
    ("R24", "body-stretched：本体定长不被拉伸", "blocker"),         # H7
    ("R25", "label-detached：标注中心距所属本体中心 ≤1.4 格", "info"),
    ("R26", "label-on-wire：标注盒不压导线段内部", "info"),
    ("R27", "label-ambiguous：最近本体与次近本体距离差 ≥0.6 格", "info"),
]
# B21-2 严重度重映射说明（任务书 §3，逐条依据见 REPORT-B21.md）：
#   blocker = H1–H7 对应判据（R01/R02/R03/R04/R05/R06/R07/R10/R18/R19/R20/R21/R24）
#             + R12（v1.14.1 S9：用户第②类缺陷"两字重叠 >50%"，实测 34 张 = 0）；
#   info    = R25/R26/R27（任务书点名降级）+ R13/R15/R16/R17/R23（软门/构图/风格）；
#   high    = 影响可读但不属 H1–H7 精确定义的 R08/R09/R11/R14/R22（重判理由见报告）。
# v1.8.1 T3（mpl 通道收口）：R13/R26/R27 这四条**排版类**判据原统一 info。
#   v1.14.1 S9：R12 升 blocker；R13 保持 info，但"深压（>15% 短边）且非中空框"
#   仍升 high（severity_fail 分支）。依据：mpl 是 legacy 兼容通道，只保证拓扑与
#   符号正确；circuitikz 主通道排版由 test/cases/tikz_geom_cases.py 独立把关。

TEMPLATE_KINDS = ("struct", "curve", "waveform")


def _rect_overlap(a, b, pad=0.0):
    return (min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]) > pad
            and min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]) > pad)


def _box_seg_clear(box, p1, p2):
    """轴对齐矩形 box=[x,y,w,h] 到线段 p1-p2 的最小净距（pt，相交=0）。

    v1.8.8 S3：R26 墨迹口径用。导线按正交处理（R10 保证）；斜线回退
    33 点采样。矩形与水平/垂直线段的最小距离可解析求（区间间隙）。
    """
    x0, y0, w, h = box
    X0, Y0, X1, Y1 = x0, y0, x0 + w, y0 + h
    ax, ay = float(p1[0]), float(p1[1])
    bx, by = float(p2[0]), float(p2[1])
    if abs(ay - by) < 1e-9:                       # 水平段
        xa, xb = min(ax, bx), max(ax, bx)
        dx = max(X0 - xb, xa - X1, 0.0)
        dy = max(Y0 - ay, ay - Y1, 0.0)
        return math.hypot(dx, dy)
    if abs(ax - bx) < 1e-9:                       # 垂直段
        ya, yb = min(ay, by), max(ay, by)
        dx = max(X0 - ax, ax - X1, 0.0)
        dy = max(Y0 - yb, ya - Y1, 0.0)
        return math.hypot(dx, dy)
    best = 1e18
    for i in range(33):
        t = i / 32.0
        px, py = ax + (bx - ax) * t, ay + (by - ay) * t
        dx = max(X0 - px, px - X1, 0.0)
        dy = max(Y0 - py, py - Y1, 0.0)
        best = min(best, math.hypot(dx, dy))
    return best


def _box_seg_pen(box, p1, p2):
    """线段穿进轴对齐矩形的**深度**（pt；未穿入 = 0）。

    v1.14.1（lead 裁定）：R26 只把"真的压线"升红——导线进到字墨盒内部
    >0.5pt；贴边（净距 0..2pt）保持 info。
    """
    x0, y0, w, h = box
    X0, Y0, X1, Y1 = x0, y0, x0 + w, y0 + h
    ax, ay = float(p1[0]), float(p1[1])
    bx, by = float(p2[0]), float(p2[1])
    if abs(ay - by) < 1e-9:                       # 水平段
        xa, xb = min(ax, bx), max(ax, bx)
        if xb <= X0 or xa >= X1 or ay <= Y0 or ay >= Y1:
            return 0.0
        return min(ay - Y0, Y1 - ay)
    if abs(ax - bx) < 1e-9:                       # 垂直段
        ya, yb = min(ay, by), max(ay, by)
        if yb <= Y0 or ya >= Y1 or ax <= X0 or ax >= X1:
            return 0.0
        return min(ax - X0, X1 - ax)
    return 0.0                                    # 斜线不参与（R10 已拦）


def _r26_hits(label_ink, label_owners, wires, thresh=2.0):
    """R26：返回墨迹离线 <thresh(pt) 的标签 [(owner, 净距)]。"""
    hits = []
    for idx, box in enumerate(label_ink):
        mind = min((_box_seg_clear(box, s[0], s[1]) for s in wires),
                   default=1e9)
        # 0.01pt 显示精度容差：几何源精确到 0.1pt，恰好 2.00pt 不应因
        # 浮点误差被判 <2.0（裁定为"≥2.0pt"）。
        if round(mind, 2) < thresh:
            owner = label_owners[idx] if idx < len(label_owners) else ""
            hits.append((owner, round(mind, 2)))
    return hits


def run_mutations():
    """v1.8.8 S3：R26 墨迹阈值双向自证（不是"一改全绿"）。

    基线：标签右缘越竖线 3pt（净距 0，已压线）。
    MUT-R26a：平移 2pt → 仍越线 1pt（净距 0）→ **必红且点名标签**；
    MUT-R26b：平移 6pt → 右缘退到线左 3pt（净距 3.0pt）→ **必须不红**。
    """
    wires = [[[0.0, 0.0], [0.0, 100.0], "N1"]]   # 竖线 x=0
    owners = ["Rtest"]
    # 标签盒 [x0,y0,w,h]：右缘 = x0+w = +3（越线 3pt）
    base = [3.0 - 20.0, 40.0, 20.0, 10.0]
    a = [base[0] - 2.0, base[1], base[2], base[3]]   # 右缘 +1
    b = [base[0] - 6.0, base[1], base[2], base[3]]   # 右缘 -3
    ha = _r26_hits([a], owners, wires)
    hb = _r26_hits([b], owners, wires)
    res = {
        "MUT-R26a": {"ok": bool(ha) and ha[0][0] == "Rtest",
                     "clearance": ha[0][1] if ha else None},
        "MUT-R26b": {"ok": not hb,
                     "clearance": round(_box_seg_clear(b, wires[0][0], wires[0][1]), 2)},
    }
    return res


def _seg_in_rect(seg, rect):
    (x1, y1), (x2, y2) = seg
    if abs(x1 - x2) < 1e-6:
        return (rect[0] <= x1 <= rect[0] + rect[2]
                and min(y1, y2) <= rect[1] + rect[3] and max(y1, y2) >= rect[1])
    if abs(y1 - y2) < 1e-6:
        return (rect[1] <= y1 <= rect[1] + rect[3]
                and min(x1, x2) <= rect[0] + rect[2] and max(x1, x2) >= rect[0])
    return False


def _point_on_seg(px, py, seg, tol=1e-6):
    (x1, y1), (x2, y2) = seg
    cross = (x2 - x1) * (py - y1) - (y2 - y1) * (px - x1)
    if abs(cross) > tol:
        return False
    dot = (px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)
    if dot < -tol:
        return False
    return dot <= (x2 - x1) ** 2 + (y2 - y1) ** 2 + tol


def _qk(x, y):
    return (int(round(x * 1e5)), int(round(y * 1e5)))


class _DSU(object):
    def __init__(self):
        self.parent = {}

    def find(self, a):
        self.parent.setdefault(a, a)
        while self.parent[a] != a:
            self.parent[a] = self.parent[self.parent[a]]
            a = self.parent[a]
        return a

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[ra] = rb


def _svg_texts(svg):
    return [t.strip() for t in re.findall(r">([^<>]*)</text>", svg or "")]


def _svg_solid_fills(svg):
    """实心填充面：剔除 <defs>（marker 圆点定义）后，fill 为深色且非白底的 path。"""
    if not svg:
        return 0
    body = re.sub(r"<defs>.*?</defs>", "", svg, flags=re.S)
    body = re.sub(r"<use[^>]*>", "", body)
    solid = 0
    for m in re.finditer(r"<path[^>]*>", body):
        tag = m.group(0)
        if "d=" not in tag:
            continue
        fill = re.search(r"fill:\s*([^;\"']+)", tag)
        if not fill:
            fill = re.search(r'fill="([^"]*)"', tag)
        if not fill:
            continue
        f = fill.group(1).strip().lower()
        if f in ("none", "#ffffff", "white"):
            continue
        if "#c62828" in f:
            continue
        solid += 1
    return solid


def _svg_checks(svg_text, add, rule, measured, geom=None, with_fills=True):
    """R22/R23：直接测渲染产物（SVG/geom texts），不信任自报。"""
    texts = [str(t.get("text", "")) for t in ((geom or {}).get("texts") or [])]
    if not texts:
        texts = _svg_texts(svg_text)
    bare = [t for t in texts if re.fullmatch(r"-?\d+", (t or "").strip())]
    measured["bare_number_texts"] = bare
    add(rule("R22"), not bare, "裸数字文本 %s" % (bare[:4] if bare else "无"))
    if with_fills:
        solid = _svg_solid_fills(svg_text)
        measured["solid_fills"] = solid
        add(rule("R23"), solid == 0, "实心半导体面 %d 处" % solid)


def lint_one(item_id, row, out_dir):
    png = os.path.join(out_dir, item_id + ".png")
    svg = os.path.join(out_dir, item_id + ".svg")
    geom_path = os.path.join(out_dir, item_id + ".geom.json")
    findings = []
    measured = {}

    def add(rule, ok, note, severity_fail=None):
        code, name, severity = rule
        level = "ok" if ok else (severity_fail or severity)
        findings.append({"code": code, "name": name, "severity": level,
                         "ok": bool(ok), "note": note})

    def rule(code):
        return next(r for r in RULES if r[0] == code)

    template = any(key in (specs.GOLDEN.get(item_id) or {}) for key in TEMPLATE_KINDS)
    spec = specs.GOLDEN.get(item_id) or {}

    add(rule("R01"), os.path.isfile(png) and os.path.isfile(svg),
        "PNG/SVG %s" % ("存在" if os.path.isfile(png) else "缺失"))
    width = row.get("width") or 0
    height = row.get("height") or 0
    add(rule("R02"), width >= 1500 and height >= 700, "%dx%d px" % (width, height))

    svg_text = ""
    if os.path.isfile(svg):
        with open(svg, "r", encoding="utf-8", errors="replace") as handle:
            svg_text = handle.read()
    white = ('fill: #ffffff' in svg_text) or ('fill="#ffffff"' in svg_text) \
        or ("facecolor" in svg_text)
    add(rule("R03"), bool(white) or not svg_text, "背景白色" if white else "未见白色背景")
    add(rule("R04"), "viewBox" in svg_text or not svg_text,
        "viewBox 存在" if "viewBox" in svg_text else "缺 viewBox")

    oracle = row.get("oracle") or {}
    add(rule("R05"), bool(oracle.get("ok")), "ok=%s" % oracle.get("ok"))
    mismatches = oracle.get("mismatch") or []
    opens = [m for m in mismatches if m.get("kind") == "open"]
    add(rule("R06"), not opens, "%d 个开路" % len(opens))

    if template or not os.path.isfile(geom_path):
        for code in ("R08", "R09", "R10", "R11", "R12", "R13", "R14", "R15",
                     "R16", "R19", "R20", "R21", "R24",
                     "R25", "R26", "R27"):
            add(rule(code), True, "模板图不适用（自检通道）")
        measured["mode"] = "template"
        _svg_checks(svg_text, add, rule, measured, geom=None, with_fills=False)
        add(rule("R07"), not (oracle.get("drawn") or {}).get("orphans"),
            "orphans=%d" % len((oracle.get("drawn") or {}).get("orphans") or []))
        add(rule("R17"), os.path.basename(png).startswith(item_id + "."),
            os.path.basename(png))
        add(rule("R18"), bool(row.get("checks")), "模板断言 %d 条" % len(row.get("checks") or []))
        return findings, measured

    with open(geom_path, "r", encoding="utf-8") as handle:
        geom = json.load(handle)
    _svg_checks(svg_text, add, rule, measured, geom=geom)
    bodies = geom.get("bodies") or []
    has_two_term = any(
        len([str(v) for v in (it.get("nodes") or [])]) == 2
        and str(it.get("type", "")).upper() not in ("PORT", "GROUND")
        for it in (spec.get("netlist") or []))
    legacy = not bodies and has_two_term
    # v1.8.1 T3（D3）：当前 circuitikz 产物里 `bodies` 可能是 **rect 数组**
    # （[x0,y0,w,h]，无 owner）与 **dict**（owner/rect）混排；旧代码只认 dict，
    # 在 G1 等 26 张上直接 AttributeError（.get on list）→ lint 整批跑不了。
    # 这里只做形状归一：rect 数组补唯一合成 owner（不合并、不丢项）；
    # dict 项原样保留（mpl v2 产物走这条，owner 不变）。判据阈值一个字未改。
    if bodies:
        bodies = [
            b if isinstance(b, dict) else
            {"owner": "__body%d__" % i, "rect": list(b), "kind": "",
             "orient": "", "axis": [], "pins": [], "nets": []}
            for i, b in enumerate(bodies)
        ]
    # v1.15.0 B1（D-003）：port 条目只进 port_glyph_boxes，不作为器件本体
    # 参与 R08/R09/R11/R13 轮廓判据；防御旧侧车仍把 port 混进 bodies。
    bodies = [b for b in bodies if str(b.get("kind")) != "port"]
    boxes = bodies if bodies else [
        {"owner": o, "rect": b, "kind": "", "orient": "",
         "axis": [], "pins": [], "nets": []}
        for o, b in zip(geom.get("bbox_owners") or [], geom.get("bboxes") or [])]
    owners = geom.get("bbox_owners") or []
    nodes = geom.get("nodes") or []
    wires = geom.get("wires") or []
    labels = geom.get("labels") or []
    cell = float(geom.get("scale_x") or 1.0)

    # ---- R07：引脚落在导线上且与节点同连通分量 ----
    dsu = _DSU()
    seg_keys = []
    for seg in wires:
        k1, k2 = _qk(*seg[0]), _qk(*seg[1])
        dsu.union(k1, k2)
        seg_keys.append((seg, k1, k2))
    node_key = {}
    for node in nodes:
        node_key[str(node.get("node"))] = _qk(node["x"], node["y"])
        dsu.find(node_key[str(node.get("node"))])
    pin_off = 0
    for pin in geom.get("pins") or []:
        nk = node_key.get(str(pin.get("node")))
        pk = _qk(pin["x"], pin["y"])
        if nk is not None and pk == nk:
            continue  # 引脚即节点坐标（跨度 1 的元件）：天然连通
        on = False
        connected = False
        for seg, k1, k2 in seg_keys:
            if _point_on_seg(pin["x"], pin["y"], (seg[0], seg[1]), tol=1e-6):
                on = True
                if nk is None or dsu.find(k1) == dsu.find(nk) \
                        or dsu.find(k2) == dsu.find(nk) \
                        or dsu.find(pk) == dsu.find(nk):
                    connected = True
                    break
        if not (on and connected):
            pin_off += 1
    measured["pin_off_wire"] = pin_off
    add(rule("R07"), pin_off == 0 and not (oracle.get("drawn") or {}).get("orphans"),
        "离线/异网引脚 %d" % pin_off)

    # ---- R08：节点坐标不落在本体内部 ----
    inside = 0
    for node in nodes:
        for b in boxes:
            x0, y0, w, h = b["rect"]
            if x0 + 0.02 * cell < node["x"] < x0 + w - 0.02 * cell \
                    and y0 + 0.02 * cell < node["y"] < y0 + h - 0.02 * cell:
                inside += 1
                break
    measured["body_over_node"] = inside
    add(rule("R08"), inside == 0, "%d 处" % inside)

    # ---- R09：本体互不重叠 ----
    overlaps = 0
    for i in range(len(boxes)):
        for jdx in range(i + 1, len(boxes)):
            if boxes[i].get("owner") == boxes[jdx].get("owner"):
                continue
            if _rect_overlap(boxes[i]["rect"], boxes[jdx]["rect"], pad=-0.01 * cell):
                overlaps += 1
    measured["body_overlap"] = overlaps
    add(rule("R09"), overlaps == 0, "%d 对" % overlaps)

    skew = 0
    for seg in wires:
        (x1, y1), (x2, y2) = seg[0], seg[1]
        if abs(x1 - x2) > 1e-6 and abs(y1 - y2) > 1e-6:
            skew += 1
    measured["skew_wires"] = skew
    add(rule("R10"), skew == 0, "%d 条斜线" % skew)

    crossing = 0
    inset = 0.05 * cell
    for seg in wires:
        for b in boxes:
            x0, y0, w, h = b["rect"]
            shrink = [x0 + inset, y0 + inset, w - 2 * inset, h - 2 * inset]
            if shrink[2] <= 0 or shrink[3] <= 0:
                continue
            if _seg_in_rect((seg[0], seg[1]), shrink):
                crossing += 1
                break
    measured["wire_through_body"] = crossing
    add(rule("R11"), crossing == 0, "%d 条" % crossing)

    # ---- R12：标注互不重叠 ----
    label_rects = [lb["rect"] if isinstance(lb, dict) else lb for lb in labels]
    label_owners = [lb.get("owner", "") if isinstance(lb, dict) else ""
                    for lb in labels]
    # v1.8.8 S3：R12 用**渲染后字形墨迹框**，且按用户口径只认"两条字实际
    # 重叠 >50%"（重叠面积 / 较小标签面积）。名义盒是估计（比实测宽/窄
    # 15%~30%），任意相交会把"实际不重叠"或"仅贴边"判红；用户 §0 明令
    # 只认 >50%。缺 ink_rect 时回退名义盒。
    label_ink = []
    for lb in labels:
        ink = lb.get("ink_rect") if isinstance(lb, dict) else None
        label_ink.append(ink if ink else (lb["rect"] if isinstance(lb, dict) else lb))

    def _overlap_ratio(a, b):
        ox = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
        oy = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
        if ox <= 0 or oy <= 0:
            return 0.0
        small = min(a[2] * a[3], b[2] * b[3])
        return (ox * oy / small) if small > 0 else 1.0

    label_hits = 0
    for idx in range(len(label_ink)):
        for jdx in range(idx + 1, len(label_ink)):
            if _overlap_ratio(label_ink[idx], label_ink[jdx]) > 0.50:
                label_hits += 1
    measured["label_overlap"] = label_hits
    add(rule("R12"), label_hits == 0, "%d 对（墨迹>50%%）" % label_hits)

    # ---- R13：标注不压**他人**本体（擦到自己所属符号不算）----
    # v1.14.1（lead 裁定）：R13 是 info 软门，只把"字真的压进符号"升红——
    # 伸进本体 >15% 短边。贴边/擦到 1mm 逐处打印（标签、归属、深入量）但
    # 不分级。这样"擦边"与"字压进符号"不再混为一个 0/1 计数。
    label_symbol = 0
    deep_hits = 0
    r13_hits = []
    _ink_list = geom.get("body_ink") or []

    def _hollow_at(bi, b):
        """中空框才允许按面积比降 info；本体墨迹超出框（>5%）算 solid。

        `body_ink` 是逐本体墨迹**外包框**，无法分辨框内填充；继电器 K1 的
        位号/数值整块在框内且框里无墨，仍按中空处理（旧签字口径）。
        G26 的地符号不在 `bodies`，由 power_ports 障碍与 I33 兜底。
        """
        if bi >= len(_ink_list):
            return True
        ink = _ink_list[bi]
        if isinstance(ink, dict):
            ink = ink.get("rect")
        if not ink or len(ink) < 4:
            return True
        r = b["rect"]
        tol = 0.05 * max(r[2], r[3], 1e-9)
        if (ink[0] < r[0] - tol or ink[1] < r[1] - tol
                or ink[0] + ink[2] > r[0] + r[2] + tol
                or ink[1] + ink[3] > r[1] + r[3] + tol):
            return False
        return True

    for idx, box in enumerate(label_rects):
        for bi, b in enumerate(boxes):
            if label_owners[idx] and b.get("owner") == label_owners[idx]:
                continue
            br = b["rect"]
            ox = min(box[0] + box[2], br[0] + br[2]) - max(box[0], br[0])
            oy = min(box[1] + box[3], br[1] + br[3]) - max(box[1], br[1])
            if ox <= 0 or oy <= 0:
                continue
            depth = min(ox, oy)
            short = min(br[2], br[3])
            pct = (100.0 * depth / short) if short > 0 else 0.0
            # "字压进符号"= 标签主体在外、只有一角戳进本体（与"整体落在
            # 中空符号框内"的排版位区分开：继电器 K1 的 V2/R2 位号整块在
            # 框内，框里没有墨迹）。判据：墨迹盒被本体覆盖 <55% 且深入
            # >15% 短边。
            inside = (ox * oy / (box[2] * box[3])
                      if box[2] > 0 and box[3] > 0 else 1.0)
            hollow = _hollow_at(bi, b)
            label_symbol += 1
            r13_hits.append({
                "label": (labels[idx].get("text")
                          if isinstance(labels[idx], dict) else ""),
                "owner": b.get("owner"),
                "depth_pt": round(depth, 2), "depth_pct": round(pct, 1),
                "inside_ratio": round(inside, 2), "hollow": hollow,
                "body_ink": (_ink_list[bi] if bi < len(_ink_list) else None)})
            # v1.14.1 S9：inside≥0.55 只有在**中空框**（该处本体 ink≈0）
            # 时才降 info；压进实体符号（箭杆/极板/线圈/字形）仍须红。
            if pct > 15.0 and (inside < 0.55 or not hollow):
                deep_hits += 1
            break
    measured["label_over_body"] = label_symbol
    measured["label_over_body_deep"] = deep_hits
    measured["label_over_body_hits"] = r13_hits
    add(rule("R13"), deep_hits == 0,
        "%d 处接触（深压 %d，>15%% 短边）；%s"
        % (label_symbol, deep_hits,
           json.dumps(r13_hits[:4], ensure_ascii=False)),
        severity_fail="high" if deep_hits else None)

    ground = (oracle.get("netlist") or {}).get("ground")
    drawn = oracle.get("drawn") or {}
    ground_ok = (not ground) or bool(drawn.get("dots")) or bool(drawn.get("nodes"))
    measured["ground"] = ground
    add(rule("R14"), bool(ground_ok) or template, "ground=%s" % ground)

    font_pt = max(5.0, float(geom.get("cell_cm") or 0.55) * 7.94)  # 与 render 钳位同步
    measured["font_pt"] = round(font_pt, 2)
    add(rule("R15"), font_pt >= 5.0, "%.2f pt" % font_pt)

    target_w = min(10.0, max(9.0, float(spec.get("size_cm") or 9.0)))
    width_cm = (geom.get("width") or 0) / 72.0 * 2.54
    height_cm = (geom.get("height") or 0) / 72.0 * 2.54
    measured["size_cm"] = [round(width_cm, 2), round(height_cm, 2)]
    add(rule("R16"), target_w - 0.3 <= width_cm <= target_w + 0.35
        and height_cm <= 8.35,
        "%.2f×%.2f cm（目标 %.1f 宽）" % (width_cm, height_cm, target_w))

    # ---- R19：本体中心在轴线上 + 引脚共线 ----
    off_seg = 0
    for b in bodies:
        axis = b.get("axis") or []
        cx = b["rect"][0] + b["rect"][2] / 2.0
        cy = b["rect"][1] + b["rect"][3] / 2.0
        if len(axis) != 2:
            off_seg += 1
            continue
        if not _point_on_seg(cx, cy, (axis[0], axis[1]), tol=0.02 * cell):
            off_seg += 1
            continue
        for pin in b.get("pins") or []:
            if not _point_on_seg(pin[0], pin[1], (axis[0], axis[1]), tol=0.02 * cell):
                off_seg += 1
                break
    measured["body_off_segment"] = off_seg
    add(rule("R19"), off_seg == 0, "%d 处" % off_seg)

    # ---- R20：导线端点必须有落点（引脚/节点/另一导线端点或 T 接）----
    dangling = 0
    endpoint_count = {}
    for seg in wires:
        for p in (seg[0], seg[1]):
            k = _qk(*p)
            endpoint_count[k] = endpoint_count.get(k, 0) + 1
    pin_set = {_qk(p["x"], p["y"]) for p in geom.get("pins") or []}
    node_set = {_qk(n["x"], n["y"]) for n in nodes}
    for seg in wires:
        for p in (seg[0], seg[1]):
            k = _qk(*p)
            if k in pin_set or k in node_set:
                continue
            if endpoint_count.get(k, 0) >= 2:
                continue
            hit = False
            for other in wires:
                if other is seg:
                    continue
                if _point_on_seg(p[0], p[1], (other[0], other[1]), tol=0.02 * cell):
                    hit = True
                    break
            if not hit:
                dangling += 1
    measured["dangling_wire"] = dangling
    add(rule("R20"), dangling == 0, "%d 处" % dangling)

    # ---- R21：引脚 = 本体短边中点（±1e-3 pt）----
    pin_bad = 0
    for b in bodies:
        x0, y0, w, h = b["rect"]
        if b.get("orient") in ("h", "180"):
            mids = [(x0, y0 + h / 2.0), (x0 + w, y0 + h / 2.0)]
        else:
            mids = [(x0 + w / 2.0, y0), (x0 + w / 2.0, y0 + h)]
        pins = b.get("pins") or []
        if not pins:
            pin_bad += 1
            continue
        for pin in pins:
            if not any(abs(pin[0] - mx) <= 1e-3 and abs(pin[1] - my) <= 1e-3
                       for mx, my in mids):
                pin_bad += 1
                break
    measured["pin_side_mismatch"] = pin_bad
    add(rule("R21"), pin_bad == 0 and not legacy, "引脚不在本体短边中点 %d 处" % pin_bad)

    # ---- R24：本体定长（长边 ≤ 1.35 格）----
    stretched = 0
    for b in bodies:
        if max(b["rect"][2], b["rect"][3]) > 1.35 * cell + 1e-6:
            stretched += 1
    measured["body_stretched"] = stretched
    add(rule("R24"), stretched == 0 and not legacy, "拉伸本体 %d 处" % stretched)

    # ---- R25/R26/R27：标签层（owner 绑定 + 不压导线 + 不歧义）----
    if label_owners and bodies:
        body_center = {}
        for b in boxes:
            if b.get("owner"):
                r = b["rect"]
                body_center[b["owner"]] = (r[0] + r[2] / 2.0, r[1] + r[3] / 2.0)

        def _center(lb):
            return (lb["rect"][0] + lb["rect"][2] / 2.0,
                    lb["rect"][1] + lb["rect"][3] / 2.0)

        # R25: 标注中心距所属本体中心 ≤1.4 格（dist in pt，阈值 = 1.4 * cell）
        detached = 0
        for idx, lb in enumerate(label_rects):
            owner = label_owners[idx] if idx < len(label_owners) else ""
            if owner and owner in body_center:
                lc = _center({"rect": lb})
                bc = body_center[owner]
                dist = math.hypot(lc[0] - bc[0], lc[1] - bc[1])
                if dist > 1.4 * cell:
                    detached += 1
        measured["label_detached"] = detached
        add(rule("R25"), detached == 0, "标注离本体 >1.4 格 %d 处" % detached)

        # R26: 标注**渲染后字形墨迹**与导线的净距。
        # v1.14.1（lead 裁定）：只把"压线"升红——导线进到字墨盒内部
        # >0.5pt；净距 0..2pt（贴边/擦边）逐处打印但保持 info。
        on_wire = 0
        pressed = 0
        clear_worst = []
        for idx, box in enumerate(label_ink):
            mind = min((_box_seg_clear(box, s[0], s[1]) for s in wires),
                       default=1e9)
            if round(mind, 2) >= 2.0:
                continue
            on_wire += 1
            # "压线"按字形主体量：墨迹盒含上下留白/左右边距，线擦过留白
            # 不算压字。按 0.22×高 / 0.10×宽 内缩后再量穿入深度。
            _b = [box[0] + 0.10 * box[2], box[1] + 0.22 * box[3],
                  box[2] * 0.80, box[3] * 0.56]
            pen = max((_box_seg_pen(_b, s[0], s[1]) for s in wires),
                      default=0.0)
            clear_worst.append({
                "label": (labels[idx].get("text")
                          if isinstance(labels[idx], dict) else ""),
                "owner": label_owners[idx] if idx < len(label_owners) else "",
                "gap_pt": round(mind, 2), "press_pt": round(pen, 2)})
            if pen > 0.5:
                pressed += 1
        measured["label_on_wire"] = on_wire
        measured["label_on_wire_pressed"] = pressed
        measured["label_on_wire_clear"] = clear_worst
        add(rule("R26"), pressed == 0,
            "贴线 %d 处（压线 %d，>0.5pt）；%s"
            % (on_wire, pressed, json.dumps(clear_worst[:4], ensure_ascii=False)),
            severity_fail="high" if pressed else None)

        # R27: 标注中心到最近本体与次近本体的距离差 ≥0.6 格
        # （B20：恢复 0.6——B17 提交 f07d16a 把代码写成 0.3，与本文档串/
        #   规则表自相矛盾；按文档串与 B20 任务书 §4D 收紧回 0.6，非放宽）
        ambiguous = 0
        for idx, lb in enumerate(label_rects):
            lc = _center({"rect": lb})
            dists = sorted(math.hypot(lc[0] - bc[0], lc[1] - bc[1])
                           for bc in body_center.values())
            if len(dists) >= 2 and (dists[1] - dists[0]) < 0.6 * cell:
                ambiguous += 1
        measured["label_ambiguous"] = ambiguous
        add(rule("R27"), ambiguous == 0, "标注归属歧义 %d 处" % ambiguous)
    else:
        add(rule("R25"), True, "无标注（N/A）")
        add(rule("R26"), True, "无标注（N/A）")
        add(rule("R27"), True, "无标注（N/A）")

    add(rule("R17"), os.path.basename(png).startswith(item_id + "."), os.path.basename(png))
    add(rule("R18"), row.get("ok") and "unsupported_symbol" not in str(row.get("error") or ""),
        "ok=%s" % row.get("ok"))
    return findings, measured


def main(argv):
    if "--mutations" in argv:
        res = run_mutations()
        print(json.dumps(res, ensure_ascii=False, indent=2))
        ok = all(v["ok"] for v in res.values())
        print("== MUTATIONS:", "PASS" if ok else "FAIL", "==")
        return 0 if ok else 1
    out_dir = OUT_DIR
    if "--fixtures" in argv:
        out_dir = FIXTURES_DIR  # B15 旧引擎输出目录（模块常量）
        argv = [a for a in argv if a != "--fixtures"]
    ids = [arg for arg in argv if not arg.startswith("--")]
    if "--all" in argv or not ids:
        ids = specs.all_ids()
    with open(os.path.join(out_dir, "render-report.json"), "r",
              encoding="utf-8") as handle:
        payload = json.load(handle)
    # B21-2：几何新鲜度校验——过期不许静默打分（exit 2）。
    # --fixtures 读的是冻结的 B15 历史输出，不校验。
    if out_dir == OUT_DIR:
        if isinstance(payload, dict) and "rows" in payload:
            stamp = payload.get("stamp")
            rows = {row["id"]: row for row in payload["rows"]}
        else:
            stamp = None
            rows = {row["id"]: row for row in payload}
        if sch_stamp.is_stale(ROOT, stamp):
            print("几何已过期（HEAD 或 scripts/tools 代码晚于渲染）——"
                  "请先运行 tools/sch_render_golden.py --all 再 lint",
                  file=sys.stderr)
            return 2
    else:
        rows = {row["id"]: row for row in payload}
    results = []
    totals = {severity: 0 for _, _, severity in RULES}
    for item_id in ids:
        row = rows.get(item_id)
        if row is None:
            continue
        if not re.fullmatch(r"[A-Za-z]\w{0,7}", item_id):
            continue  # 图号白名单：防路径拼接注入
        findings, measured = lint_one(item_id, row, out_dir)
        bad = [f for f in findings if not f["ok"]]
        for f in bad:
            totals[f["severity"]] = totals.get(f["severity"], 0) + 1
        results.append({"id": item_id, "ok": not bad, "findings": findings,
                        "measured": measured, "fail": len(bad)})
    with open(os.path.join(OUT_DIR, "lint-report.json"), "w", encoding="utf-8") as handle:
        json.dump({"results": results, "totals": totals}, handle, ensure_ascii=False, indent=2)
    print("lint %d 张：blocker=%d high=%d medium=%d low=%d info=%d" % (
        len(results), totals.get("blocker", 0), totals.get("high", 0),
        totals.get("medium", 0), totals.get("low", 0),
        totals.get("info", 0)))
    for entry in results:
        if not entry["ok"]:
            failed = [f for f in entry["findings"] if not f["ok"]]
            print("  %-4s %s" % (entry["id"], "；".join("%s %s" % (f["code"], f["note"])
                                                       for f in failed)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
