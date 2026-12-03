#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.6 机判门：符号规范三判据（任务书 §3.3）。

S0 结构：注册表 ≥70 可绘类；每类每引脚 etype 六值内；STD_REF/BRIEF_ZH
        全覆盖；规范表行数=键数；校样格位唯一且与键集一致。
S1 形状：每类按 make_symbol_sheet 同一产品链渲 standalone，吃**最终 SVG
        墨迹**（自解析 path 曲线+直线+fill）断言必含/禁含图元；文本类断言
        走 PDF 文本层（15 文本类一次批量编译，GATEKIND 哨兵切分）。
S2 不混淆：96×96 **符号级**位图两两差异度 ≥ 绝对下限（原"组内不得高于
        组外中位数"口径对合法相似族不可达，实测定标见 S2 段注释）。
S3 变异：MUT-S1..S4 各改一处发射，对应判据必须真红。

先红记录：v1.7.5 树上 S1 首跑红项清单见 REPORT-v1.7.6 §2。
第二轮门自证修复（2026-11-15）：M 拆子路径 / fill 缺省=黑 / <use> 展开 /
目标圆剔除宿主白圆副本 / K=28.35×scalebox 实测 / I·V·受控源·晶体管箭头
改黑填充判据 / 文本批量编译——见 parse_ink 与 _target_circle docstring。
"""
import io
import json
import math
import os
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(ROOT, "scripts"), os.path.join(ROOT, "tools"),
           os.path.join(ROOT, ".pylibs")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
os.chdir(ROOT)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import schematic_tikz            # noqa: E402
import schematic_v2 as v2mod     # noqa: E402
import schematic_symbols as sym  # noqa: E402
import tikz_emit                 # noqa: E402
from PIL import Image            # noqa: E402

OUT = "test/out/v176-gate"
sys.path.insert(0, os.path.join(ROOT, "tools"))
import make_symbol_sheet as sheet_mod  # noqa: E402

CHECKS = 0
FAILS = []
REDLOG = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    print("%-4s %-56s %s" % ("PASS" if ok else "FAIL", name, str(note)[:80]))
    if not ok:
        FAILS.append(name)


def expect_red(name, ok):
    """S3 专用：期望红（ok=False 才算变异生效）。"""
    global CHECKS
    CHECKS += 1
    print("%-4s %-56s %s" % ("RED" if not ok else "FAIL", name,
                             "变异未致红" if ok else "真红"))
    if ok:
        FAILS.append(name)


# ---------------------------------------------------------------------------
# SVG 墨迹解析（门内自含，不动 oracle.parse_svg 的连通判据口径）
# ---------------------------------------------------------------------------
_PT = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"


def _mat(node):
    m = re.match(r"matrix\((.*)\)", node.get("transform") or "")
    if m:
        vals = [float(v) for v in m.group(1).split(",")]
        return vals
    return [1, 0, 0, 1, 0, 0]


def _mul(a, b):
    return [a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1],
            a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
            a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5]]


def _ap(m, x, y):
    return (m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5])


def data_of(node):
    return node.get("d", "") or ""


def parse_ink(svg_path):
    """SVG → {"polys": [(pts, fill)], "segs": [(p1,p2)], "scale": s}；曲线按 12 段采样。

    使用**局部坐标游标**（lx, ly），元素矩阵只在落点时应用；相对命令
    （小写 m/l/h/v/c/q）按规范累加游标 —— 首轮修复（29 红根因：旧实现把
    已变换坐标当局部游标，相对 C 控制点错位）。

    第二轮修复（本轮门自证发现的三条"门看不见"）：
    - **按 M 拆子路径**：旧实现把一条 path 里的多个 M 段串成一个 poly，
      在子路径之间造出虚假连线（产品 SVG 里多子路径 path 很常见——实测
      I 格 12 处、V 格 14 处），符号开档被"焊死"还派生幻影长段。
    - **M 后续坐标对 = 隐式 L**（SVG 规范）：`M x y x2 y2 …` 的后续对旧
      实现当成新 M —— 箭头/菱形这类一条 path 多点的图元被撕成单点碎
      poly（Q_npn 发射极箭头、E/F/G/H 菱形斜边、M_pmos 沟道箭头全灭，
      S1 第二轮 6 红的根因）。
    - **fill 缺省 = 黑**：pymupdf 对黑填充省略 fill 属性，旧代码当 "none"
      —— stealth 箭羽、实心三角、发射极箭头在墨迹里全部隐形（S1-I 箭羽
      恒 0、MUT-S2 咬不住的根因）。只描边的路径 pymupdf 恒显式写
      fill="none"，不受影响。
    - **<use> 解析**：引用 defs 中非 font_* 的 path 时按复合矩阵展开
      （font_* 是文字字形=标签层，不进形状墨迹——曲线/短段计数不被
      标签字形污染）。pymupdf 的 stealth 箭头本体是内联 path，不走
      marker，但 <use> 展开让任何 defs 化的图元不再成为盲区。
    - **scale**：全部 body path 复合矩阵 |a| 的中位数（校样页过 scalebox
      校准，实测 0.61~1.49 不等）—— K=28.35×scale 由调用方推导，替换
      28.35 硬编码（旧值使全部 K 相对阈值系统性偏 1.62 倍）。
    """
    root = ET.parse(svg_path).getroot()
    xlink = "{http://www.w3.org/1999/xlink}"
    defs_lib = {}  # id -> [(d, fill, matrix)]

    def fill_of(node):
        f = node.get("fill")
        return "#000000" if f is None else f.lower()

    def collect_defs(node, m):
        for ch in node:
            tag = ch.tag.split("}")[-1]
            mm = _mul(m, _mat(ch))
            if tag == "path":
                defs_lib.setdefault(ch.get("id") or "", []).append(
                    (data_of(ch), fill_of(ch), mm))
            elif tag in ("g", "svg", "symbol"):
                collect_defs(ch, mm)
            elif tag == "use":
                href = (ch.get(xlink + "href") or ch.get("href") or "")[1:]
                um = _mul(mm, [1, 0, 0, 1,
                               float(ch.get("x") or 0.0),
                               float(ch.get("y") or 0.0)])
                for d, f, dm in defs_lib.get(href, []):
                    defs_lib.setdefault(ch.get("id") or "", []).append(
                        (d, f, _mul(um, dm)))

    collect_defs(root, [1, 0, 0, 1, 0, 0])

    polys = []
    scales = []
    dashes = []
    dash_polys = []

    def emit_path(d, fill, mm, dashed=False):
        toks = re.findall(r"[A-Za-z]|" + _PT, d)
        pts, lx, ly, cmd, start, i = [], None, None, "L", None, 0
        m_done = False  # 本条 M/m 命令的首对坐标是否已消费

        def put(x, y):
            pts.append(_ap(mm, x, y))

        def flush():
            if pts:
                polys.append((pts, fill))
                if dashed:
                    dash_polys.append((pts, fill))

        def bez(cmdname, xs):
            # xs 已是绝对局部坐标
            if lx is None:
                return
            x0, y0 = lx, ly
            if cmdname == "C":
                cx1, cy1, cx2, cy2, x, y = xs
                for k in range(1, 13):
                    t = k / 12.0
                    mt = 1 - t
                    put(mt**3 * x0 + 3 * mt**2 * t * cx1 + 3 * mt * t**2 * cx2 + t**3 * x,
                        mt**3 * y0 + 3 * mt**2 * t * cy1 + 3 * mt * t**2 * cy2 + t**3 * y)
            else:
                cx, cy, x, y = xs
                for k in range(1, 13):
                    t = k / 12.0
                    mt = 1 - t
                    put(mt * mt * x0 + 2 * mt * t * cx + t * t * x,
                        mt * mt * y0 + 2 * mt * t * cy + t * t * y)

        while i < len(toks):
            t = toks[i]
            if t.isalpha():
                cmd = t
                i += 1
                m_done = False
                if cmd in "Zz":
                    if lx is not None and start is not None:
                        put(start[0], start[1])
                    flush()
                    pts, lx, ly, start = [], None, None, None
                continue
            base, rel = cmd.upper(), cmd.islower()
            if base in ("M", "L"):
                xs = [float(toks[i]), float(toks[i + 1])]
                i += 2
                if rel and lx is not None:
                    xs = [xs[0] + lx, xs[1] + ly]
                x, y = xs
                if base == "M" and not m_done:
                    flush()  # 子路径边界：上一段到此为止，绝不连线
                    pts, start = [], None
                    start = (x, y)
                    put(x, y)
                    m_done = True
                else:
                    # L，或 M/m 的后续坐标对（SVG 规范：隐式 lineto，相对
                    # 性随本命令——m 的后续对 = 隐式 l）
                    if lx is not None:
                        put(x, y)
                lx, ly = x, y
            elif base in ("H", "V"):
                v = float(toks[i])
                i += 1
                if base == "H":
                    x = v + lx if (rel and lx is not None) else v
                    y = ly if ly is not None else 0.0
                else:
                    y = v + ly if (rel and ly is not None) else v
                    x = lx if lx is not None else 0.0
                if lx is not None:
                    put(x, y)
                lx, ly = x, y
            elif base in ("C", "Q"):
                n = 6 if base == "C" else 4
                xs = [float(v) for v in toks[i:i + n]]
                i += n
                if len(xs) != n:
                    continue
                if rel and lx is not None:
                    xs = [v + o for v, o in zip(xs, [lx, ly] * (n // 2))]
                if lx is None:
                    lx, ly = xs[0], xs[1]
                bez(base, xs)
                x, y = xs[-2], xs[-1]
                lx, ly = x, y
            else:
                i += 1
                continue
            if start is None:
                start = (lx, ly)
        flush()

    def walk(node, m):
        tag = node.tag.split("}")[-1]
        if tag in ("defs", "clipPath", "mask", "symbol"):
            return
        mm = _mul(m, _mat(node))
        if tag in ("g", "svg", "a"):
            for ch in node:
                walk(ch, mm)
            return
        if tag == "use":
            href = (node.get(xlink + "href") or node.get("href") or "")[1:]
            if href and not href.startswith("font_"):
                um = _mul(mm, [1, 0, 0, 1,
                               float(node.get("x") or 0.0),
                               float(node.get("y") or 0.0)])
                for d, f, dm in defs_lib.get(href, []):
                    emit_path(d, f, _mul(um, dm))
            return
        if tag != "path" or node.get("display") == "none":
            return
        if abs(mm[0]) > 1e-6:
            scales.append(abs(mm[0]))
        style = node.get("style") or ""
        dashattr = node.get("stroke-dasharray") or ""
        is_dash = ("dasharray" in style and "dasharray: none" not in style) \
            or (dashattr and dashattr.strip() not in ("", "none"))
        if is_dash:
            dashes.append(True)
        emit_path(data_of(node), fill_of(node), mm, dashed=bool(is_dash))

    walk(root, [1, 0, 0, 1, 0, 0])
    segs = []
    for pts, _fill in polys:
        for a, b in zip(pts, pts[1:]):
            segs.append((a, b))
    scale = sorted(scales)[len(scales) // 2] if scales else 1.0
    return {"polys": polys, "segs": segs, "scale": scale,
            "dash_paths": len(dashes), "dash_polys": dash_polys}


def parse_svg_texts(svg_path):
    """mpl SVG 的文本层：[(text, x, y)]（<text><tspan x y>，应用坐标矩阵）。

    circuitikz 通道的文字不进 SVG（走 PDF 文本层），本函数只服务 mpl 通道
    （v1.8.6 的 8 类 P1 + 8 类常用符号都走 mpl 字形）。
    """
    root = ET.parse(svg_path).getroot()
    out = []

    def mat_of(node):
        """SVG transform 全语法（mpl 文字组用 translate，不是 matrix）。"""
        s = node.get("transform") or ""
        mat = [1, 0, 0, 1, 0, 0]
        for name, args in re.findall(r"([a-zA-Z]+)\(([^)]*)\)", s):
            vals = [float(v) for v in re.split(r"[\s,]+", args.strip()) if v]
            if name == "matrix" and len(vals) == 6:
                t = vals
            elif name == "translate" and vals:
                t = [1, 0, 0, 1, vals[0], vals[1] if len(vals) > 1 else 0.0]
            elif name == "scale" and vals:
                t = [vals[0], 0, 0, vals[-1], 0, 0]
            else:
                continue
            mat = _mul(mat, t)
        return mat

    def walk(node, m):
        mm = _mul(m, mat_of(node))
        tag = node.tag.split("}")[-1]
        if tag in ("g", "svg", "a"):
            for ch in node:
                walk(ch, mm)
            return
        if tag != "text":
            return
        own = (node.text or "").strip()
        if own:
            x = float(node.get("x") or 0.0)
            y = float(node.get("y") or 0.0)
            out.append((own, *_ap(mm, x, y)))

        def collect(n, m2):
            for ch in n:
                t2 = ch.tag.split("}")[-1]
                m3 = _mul(m2, mat_of(ch))
                if t2 in ("tspan", "text"):
                    # mpl 单字符文本直接挂在 <text> 上（无 tspan 子节点）
                    txt = (ch.text or "").strip()
                    if txt:
                        x = float(ch.get("x") or 0.0)
                        y = float(ch.get("y") or 0.0)
                        out.append((txt, *_ap(m3, x, y)))
                    collect(ch, m3)
                elif t2 in ("g", "a"):
                    collect(ch, m3)

        collect(node, mm)

    walk(root, [1, 0, 0, 1, 0, 0])
    return out


def _poly_shape(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    w, h = x1 - x0, y1 - y0
    segs = [_seg_len((a, b)) for a, b in zip(pts, pts[1:])]
    med = sorted(segs)[len(segs) // 2] if segs else 0.0
    diag = math.hypot(w, h) or 1.0
    return ((x0 + x1) / 2, (y0 + y1) / 2), w, h, med / diag


def _circles_of(ink):
    """全部圆状 poly（按文档序）：[((cx,cy), r, pts, fill)]。

    圆由 4 段 C 弧采样而来（每 poly ~50 点），节点圆点/端口圆同形，
    只是半径小——调用方按半径与填充色筛选。
    破缺圆合并：dcisource 的圆在箭杆两侧开口，pymupdf 发成 2 段半弧
    （各 ~150° C 弧），单段外接框 w/h≈2.4 不是圆——两段联合外接框
    w≈h 时并成虚拟圆（I/MUT-S4 靠它看到被测电流源）。
    """
    out = []
    for pts, fill in ink["polys"]:
        if len(pts) < 8:
            continue
        c, w, h, _curv = _poly_shape(pts)
        if w <= 1 or h <= 1 or abs(w - h) > 0.25 * max(w, h):
            continue
        out.append((c, (w + h) / 4, pts, fill))
    # ---- 破缺圆：半弧对合并 ----
    arcs = []
    for pts, fill in ink["polys"]:
        if len(pts) < 8:
            continue
        c, w, h, curv = _poly_shape(pts)
        m = max(w, h)
        if (m <= 1 or not (1.4 <= (max(w, h) / min(w, h)) <= 2.6)
                or min(w, h) < 1.0 or curv > 0.15):
            continue  # 半圆弧：纵横比 ~2（dcisource 实测 2.4），弧采样短段为主
        arcs.append((pts, fill, c, w, h))
    for i in range(len(arcs)):
        for j in range(i + 1, len(arcs)):
            p1, f1, c1, w1, h1 = arcs[i]
            p2, f2, c2, w2, h2 = arcs[j]
            # 邻近约束：真破缺圆的两段弧心相距 ~1r；不同符号的弧相距几十
            # pt——不设限会把两个 dcisource 的弧配成 r≈22pt 的幻影巨圆
            # （MUT-S4 曾靠它漏红）。
            if _dist(c1, c2) > 1.2 * max(w1, h1, w2, h2):
                continue
            ux0 = min(min(p[0] for p in p1), min(p[0] for p in p2))
            ux1 = max(max(p[0] for p in p1), max(p[0] for p in p2))
            uy0 = min(min(p[1] for p in p1), min(p[1] for p in p2))
            uy1 = max(max(p[1] for p in p1), max(p[1] for p in p2))
            uw, uh = ux1 - ux0, uy1 - uy0
            if (uw <= 1.5 or uh <= 1.5
                    or abs(uw - uh) > 0.25 * max(uw, uh)):
                continue
            fill = f1 if f1 == f2 else "none"
            out.append((((ux0 + ux1) / 2, (uy0 + uy1) / 2),
                        (uw + uh) / 4, p1 + p2, fill))
    # 去重：几何相同的圆（并弧产物可能撞上已有的全圆）
    dedup = []
    for c in out:
        dup = False
        for d in dedup:
            if (_dist(c[0], d[0]) <= 0.5 and abs(c[1] - d[1]) <= 0.15 * d[1]):
                dup = True
                break
        if not dup:
            dedup.append(c)
    return dedup


def _target_circle(ink):
    """被测符号的圆。校样格是"宿主 V₁ + 被测 X1"的串联电路——格里的圆
    有：宿主 V 的白底圆、它的宏本体圆与描边副本（同位近径，实测宏本体
    r≈0.83×白圆）、被测符号的圆、节点圆点。旧 _largest_circle 恒取最大
    = 宿主 V（白圆），被测符号根本没被测（I 箭羽红的根因之一）。

    规则：圆点（r<0.4×最大 r）不参选；剔除与任一白底圆同位（圆心距
    ≤0.05wr+0.3pt）近径（|Δr|≤0.30wr）的圆；余下取最大；全被剔（V 格
    本身）则回退候选最大。
    """
    circles = _circles_of(ink)
    if not circles:
        return None
    r_max = max(c[1] for c in circles)
    cand = [c for c in circles if c[1] >= 0.4 * r_max]
    if not cand:
        cand = circles
    whites = [c for c in cand if c[3] == "#ffffff"]

    def is_white_twin(c):
        (cx, cy), r = c[0], c[1]
        for (wx, wy), wr, _p, _f in whites:
            if (math.hypot(cx - wx, cy - wy) <= 0.05 * wr + 0.3
                    and abs(r - wr) <= 0.30 * wr):
                return True
        return False

    kept = [c for c in cand if not is_white_twin(c)] or cand
    return max(kept, key=lambda c: c[1])


def _filled_arrowheads(ink, circle=None):
    """黑填充小多边形（4–6 顶点）= stealth 箭羽 / 发射极箭头 / 实心三角。

    pymupdf 对黑填充省略 fill 属性，parse_ink 已按缺省=黑归一；白底圆与
    只描边路径（显式 fill="none"）不在此列。circle 给定时只计全部顶点
    距圆心 ≤0.9r 的（圆内箭头），不给定时全局计数（晶体管发射极箭头）。
    """
    out = []
    for pts, fill in ink["polys"]:
        if not (4 <= len(pts) <= 6) or fill in ("none", "", "#ffffff"):
            continue
        if circle is not None:
            (cx, cy), r = circle[0], circle[1]
            if any(_dist(p, (cx, cy)) > 0.9 * r for p in pts):
                continue
        out.append(pts)
    return out


def _seg_len(s):
    return math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1])


# ---------------------------------------------------------------------------
# S1 每类谓词：ink = parse_ink 结果；pdf_text = 文本层；单位 = pt（K≈scale）
# ---------------------------------------------------------------------------

def _dist(p, q):
    return ((p[0] - q[0]) ** 2 + (p[1] - q[1]) ** 2) ** 0.5



def _poly_bbox(pts):
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _small_polys(ink, nmin, nmax, max_side, square_tol=None):
    """按顶点数取小多边形（不复用首尾相等：TikZ 的 --cycle 未必发 Z 命令）。"""
    out = []
    for pts, _f in ink["polys"]:
        n = len(pts)
        if n < nmin or n > nmax:
            continue
        x0, y0, x1, y1 = _poly_bbox(pts)
        w, h = x1 - x0, y1 - y0
        if max(w, h) > max_side or max(w, h) < 0.15 * max_side:
            continue
        if square_tol is not None and abs(w - h) > square_tol * max(w, h):
            continue
        out.append(pts)
    return out


def _diagonal_body_segs(ink, K):
    """门体长斜段计数：矩形门只应含正交段；弧形轮廓若被粗化为**少数长
    斜段**（dx、dy 同显著）即咬合。判据：len ≥ 0.3K 且双轴分量都
    ≥0.15×len。连线/轨/电阻箱全正交、圆点段极短，全局计数即门体计数。
    """
    n = 0
    for a, b in ink["segs"]:
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        ln = math.hypot(dx, dy)
        if ln < 0.3 * K:
            continue
        if dx >= 0.15 * ln and dy >= 0.15 * ln:
            n += 1
    return n


def _curved_body(ink, K):
    """门体弧边计数：非圆 poly 内 ≥6 连续**单调同向**短段（每段 <0.25K）。

    盾形弧被 pymupdf 展成长短不一的采样短段链（实测 25 段 2.4~4.4pt），
    单调同向成链，本探测咬合。小圆状 poly（≤0.4K：端口圆/反相泡/节点
    点）只按**几何**排除——不能用 _circles_of 的 id 匹配：其 bbox 方形
    判据（w≈h 不限尺寸）会把盾形轮廓（实测 32.4×33.7pt 近正方形）也
    当成"圆"排除掉（MUT-S3 因此失明）；描边副本同几何不同对象，id
    匹配同样会漏。电阻锯齿转向逐段翻转，不构成单调链。
    """
    n = 0
    for pts, _f in ink["polys"]:
        if len(pts) < 8:
            continue
        _c, w, h, _curv = _poly_shape(pts)
        if max(w, h) <= 0.4 * K and abs(w - h) <= 0.25 * max(w, h):
            continue
        best = run = 0
        prev_ang = None
        prev_turn = 0
        for a, b in zip(pts, pts[1:]):
            if _seg_len((a, b)) >= 0.25 * K:
                run = 0
                prev_ang = None
                continue
            ang = math.atan2(b[1] - a[1], b[0] - a[0])
            if prev_ang is not None:
                d = (ang - prev_ang + math.pi) % (2 * math.pi) - math.pi
                turn = 1 if d > 0.05 else (-1 if d < -0.05 else prev_turn)
                if turn * prev_turn < 0:
                    run = 0  # 转向翻转：锯齿不是弧
            run += 1
            if prev_ang is not None:
                prev_turn = turn if turn else prev_turn
            prev_ang = ang
            if run > best:
                best = run
        if best >= 6:
            n += 1
    return n


def _vsegs(ink):
    """竖直线段 [(x, ylo, yhi)]。"""
    out = []
    for a, b in ink["segs"]:
        if abs(a[0] - b[0]) < 1e-6:
            out.append((a[0], min(a[1], b[1]), max(a[1], b[1])))
    return out


def _hsegs(ink):
    """水平线段 [(y, xlo, xhi)]。"""
    out = []
    for a, b in ink["segs"]:
        if abs(a[1] - b[1]) < 1e-6:
            out.append((a[1], min(a[0], b[0]), max(a[0], b[0])))
    return out


def _slanted(ink, K, lmin=0.18, lmax=0.95, amin=15.0, amax=75.0):
    """长度/角度受限的斜线段（排除圆采样短段：短段 <0.18K）。"""
    out = []
    for a, b in ink["segs"]:
        dx, dy = abs(a[0] - b[0]), abs(a[1] - b[1])
        ln = math.hypot(dx, dy)
        if not (lmin * K <= ln <= lmax * K):
            continue
        ang = math.degrees(math.atan2(dy, dx))
        if amin <= ang <= amax:
            out.append((a, b, ln, ang))
    return out


def _rect_polys(ink, K, min_w=0.3, min_h=0.12, min_aspect=1.2):
    """闭合矩形 poly（4–6 点、首尾同点），返回 [(bbox, pts)]。"""
    out = []
    for pts, _f in ink["polys"]:
        if not (4 <= len(pts) <= 6):
            continue
        if _dist(pts[0], pts[-1]) > 0.02 * K:
            continue
        x0, y0, x1, y1 = _poly_bbox(pts)
        w, h = x1 - x0, y1 - y0
        if w < min_w * K or h < min_h * K:
            continue
        if max(w, h) > 2.2 * K:
            continue  # 整页底图/轴框，不是符号本体
        if max(w, h) < min_aspect * min(w, h):
            continue
        out.append(((x0, y0, x1, y1), pts))
    return out


def _small_arrows(ink, K, max_side=0.35):
    """黑填充小箭羽（排除整页底图/宿主电阻框这类大填充矩形）。"""
    out = []
    for pts in _filled_arrowheads(ink):
        x0, y0, x1, y1 = _poly_bbox(pts)
        if max(x1 - x0, y1 - y0) <= max_side * K:
            out.append(pts)
    return out


def _texts_join(svg_texts):
    return "".join(t for t, _x, _y in (svg_texts or []))


def s1_pred(kind, ink, pdf_text, K, svg_texts=None):
    circle = _target_circle(ink)
    lens = sorted((_seg_len(s) for s in ink["segs"]), reverse=True)
    curves = sum(1 for pts, _f in ink["polys"] for a, b in zip(pts, pts[1:])
                 if _seg_len((a, b)) < 0.35 * K)  # 短段=曲线采样近似
    if kind in ("I", "V"):
        # 圆取"被测符号的圆"（宿主 V₁ 白圆及其同位副本已剔除——I 箭羽
        # 假红的根因之一：旧判据测的是宿主）。箭头 = 黑填充小 poly。
        if not circle:
            return False, "无源圆"
        _c, r, _p, _f = circle
        chord = [l for l in lens if abs(l - 2 * r) < 0.25 * 2 * r]
        arrows = _filled_arrowheads(ink, circle)
        if kind == "I":
            # 电流源 = 圆 + 轴向箭头（dcisource 箭杆短于 1.4r，弦判据不适
            # 用）；箭羽是黑填充四边形，圆内必现。
            return len(arrows) >= 1, "圆内箭羽=%d r=%.1fpt" % (len(arrows), r)
        return (bool(chord) and not arrows), \
            "穿心弦=%d 圆内箭羽=%d（电压源不得有箭头）" % (len(chord), len(arrows))
    if kind == "VAC":
        if not circle:
            return False, "无源圆"
        return curves >= 4, "正弦曲线段=%d" % curves
    if kind in ("D", "D_zener", "D_schottky", "D_led", "D_var", "D_photo"):
        tri = _small_polys(ink, 3, 4, 1.2 * K)
        if not tri:
            return False, "无三角"
        solid = [f for pts, f in ink["polys"]
                 if 3 <= len(pts) <= 4 and f not in ("none", "")]
        return not solid, "三角=%d 实心填充=%d" % (len(tri), len(solid))
    if kind in ("L", "L_var", "L_core"):
        return curves >= 6, "弧段=%d（需≥6）" % curves
    if kind in ("C_pol",):
        shorts = [l for l in lens if 0.06 * K < l < 0.28 * K]
        return len(shorts) >= 2, "极性+短线=%d" % len(shorts)
    if kind in ("AND", "OR", "NOT", "NAND", "NOR", "XOR", "XNOR", "BUFFER"):
        marks = {"AND": "&", "NAND": "&", "OR": "≥1", "NOR": "≥1",
                 "XOR": "=1", "XNOR": "=1", "NOT": "1", "BUFFER": "1"}
        long_ax = [l for l in lens if l > 0.45 * K]
        # 文本层空白不敏感（实测 $=1$ 提取为 "= 1"、$\geq 1$ 为 "≥1"）
        pdf_norm = re.sub(r"\s+", "", pdf_text or "")
        ok_text = marks[kind] in pdf_norm
        if not ok_text:
            return False, "PDF 文本层无运算符 %r" % marks[kind]
        if len(long_ax) < 3:
            return False, "矩形边不足（弧边/盾形?）长直段=%d" % len(long_ax)
        if kind in ("NAND", "NOR", "XNOR", "NOT") and not circle:
            return False, "缺反相小圆"
        # 门体禁弧/禁斜（美式 D 形盾回归判据）：弧被粗化为短段链或少数长
        # 斜段，两条路径都要堵（MUT-S3 的咬合面）。
        diag = _diagonal_body_segs(ink, K)
        if diag:
            return False, "门体出现斜段 %d（盾形?）" % diag
        curved = _curved_body(ink, K)
        if curved:
            return False, "门体出现弧边 poly=%d（盾形?）" % curved
        return True, "矩形+运算符"
    if kind in ("Q_npn", "Q_pnp", "M_nmos", "M_pmos", "J_njfet", "J_pjfet",
                "IGBT"):
        # v1.7.8 A3：GB/T 4728.5 外圆断言——产品（62ebcbd）在 _NODE_MAP
        # 分支补的 \draw circle(0.5) 必须真的在墨迹里；删行/漏分支（IGBT
        # 自绘分支在 v1.7.7 就漏了圆）即红。圆度 = _circles_of 的 bbox
        # 方形判据（±0.25，写死）；尺寸下限 0.35K（外圆 r=0.5K，端口点
        # r≈0.05K，二者之间只容外圆）。_target_circle 自带宿主白圆剔除，
        # 器件格无宿主 V（_SEMI/open_ports），不会又选中白圆。
        tcirc = _target_circle(ink)
        if tcirc is None or tcirc[1] < 0.35 * K:
            return False, "缺外圆（r=%s，需 ≥0.35K=%.1fpt）" % (
                ("%.1fpt" % tcirc[1]) if tcirc else "None", 0.35 * K)
        # 发射极/沟道/栅极箭头 = 黑填充小 poly（隐式 L 修复后成 poly；
        # 栅极黑点是 50 点圆，不进 4–6 点窗）。
        arrows = _filled_arrowheads(ink)
        if kind in ("J_njfet", "J_pjfet"):
            # v1.17：JFET 必须画出「沟道 + 栅条」两条平行竖线。circuitikz
            # 的 njfet/pjfet 把栅条与沟道画在同一条 x 上（视觉=单根粗杠），
            # 这条判据把旧字形咬住；只数圆内、长度 ≥0.30K 的竖段。
            (ccx, ccy), cr = tcirc[0], tcirc[1]
            vbars = []
            for a, b in ink["segs"]:
                if abs(a[0] - b[0]) <= 0.08 * cr \
                        and abs(a[1] - b[1]) >= 0.30 * K:
                    mx = (a[0] + b[0]) / 2.0
                    my = (a[1] + b[1]) / 2.0
                    if math.hypot(mx - ccx, my - ccy) <= 0.85 * cr:
                        vbars.append((a, b))
            if len(vbars) < 2:
                return False, ("JFET 需沟道/栅条两条平行竖线（测得 %d，"
                               "外圆 r=%.1fpt）" % (len(vbars), tcirc[1]))
            return True, ("外圆 r=%.1fpt 平行竖线=%d 黑填充箭头=%d"
                          % (tcirc[1], len(vbars), len(arrows)))
        return len(arrows) >= 1, "外圆 r=%.1fpt 黑填充箭头=%d" % (
            tcirc[1], len(arrows))
    if kind in ("M_nmos_d", "M_pmos_d", "Q_photo"):
        # 耗尽 MOS / 光电三极管：GB/T 口径不带外圆，只断言黑填充箭头
        # （pymupdf 对黑填充省略 fill 属性，隐式 L 修复后成 poly）。
        arrows = _filled_arrowheads(ink)
        return len(arrows) >= 1, "黑填充箭头=%d" % len(arrows)
    if kind == "TG":
        tris = [pts for pts, _f in ink["polys"]
                if len(pts) == 4 and pts[0] == pts[-1]
                and _seg_len((pts[0], pts[1])) < 0.8 * K]
        return len(tris) >= 2, "对顶三角=%d" % len(tris)
    if kind in ("TRANSFORMER", "TRANSFORMER_RF"):
        return curves >= 12, "线圈弧段=%d（双绕组需≥12）" % curves
    if kind in ("Block", "Sum", "IC", "DEC", "ENC", "HA", "FA", "SRG", "RAM",
                "MEM", "DLatch", "TFF", "RS", "COUNTER", "MUX", "TRI",
                "SCHMITT", "JKFF"):
        want = {"DLatch": "DL", "COUNTER": "CTR", "RAM": "RAM", "MEM": "RAM",
                "JKFF": "JK", "Sum": "Σ", "FA": "FA"}.get(kind)
        if want and want not in re.sub(r"\s+", "", pdf_text or ""):
            return False, "PDF 文本层无 %r" % want
        long_ax = [l for l in lens if l > 0.45 * K]
        return len(long_ax) >= 2, "块边=%d 文本=%s" % (len(long_ax), want)
    if kind in ("E", "F", "G", "H"):
        # 本库受控源 = GB/T 菱形本体 + 控制端。特征箭头（v1.7.5/1.7.6 实装，
        # 黑填充 stealth quad）：F 菱形内竖直箭头 + 控制端箭头、G 轴向箭头
        # （to[cisource]）、H 控制端箭头；E 只画 +/− 极性，无箭头。
        diamond = _small_polys(ink, 4, 6, 1.15 * K, square_tol=0.22)
        slanted = 0
        for a2, b2 in ink["segs"]:
            dx, dy = abs(a2[0] - b2[0]), abs(a2[1] - b2[1])
            if min(dx, dy) > 0.15 * K and abs(dx - dy) < 0.25 * max(dx, dy):
                slanted += 1
        shorts = [l for l in lens if 0.06 * K < l < 0.30 * K]
        arrows = _filled_arrowheads(ink)
        ok = (bool(diamond) or slanted >= 4) and len(shorts) >= 1
        if kind in ("F", "G", "H"):
            ok = ok and len(arrows) >= 1
        return ok, "菱形=%d 斜边=%d 控制端短段=%d 黑填充箭头=%d" % (
            len(diamond), slanted, len(shorts), len(arrows))
    if kind in ("Rail", "TP", "Probe", "NC"):
        return len(lens) >= 2, "标记墨迹段=%d" % len(lens)

    # ---- v1.8.6 八类 P1 符号：形状断言吃最终 SVG 墨迹 ----
    if kind == "OPTO":
        arrows = _small_arrows(ink, K)
        vs = [s for s in _vsegs(ink) if (s[2] - s[1]) > 1.0 * K]
        pair = None
        for i in range(len(vs)):
            for j in range(i + 1, len(vs)):
                x1, lo1, hi1 = vs[i]
                x2, lo2, hi2 = vs[j]
                dx = abs(x1 - x2)
                ov = min(hi1, hi2) - max(lo1, lo2)
                if 0.02 * K < dx < 0.25 * K \
                        and ov > 0.8 * min(hi1 - lo1, hi2 - lo2):
                    pair = (min(x1, x2), max(x1, x2), max(lo1, lo2),
                            min(hi1, hi2))
                    break
            if pair:
                break
        if not pair:
            return False, "无平行双隔离线"
        xa, xb, ytop, ybot = pair
        cross = [h for h in _hsegs(ink)
                 if h[1] < xa - 0.01 * K and h[2] > xb + 0.01 * K
                 and ytop - 1 < h[0] < ybot + 1]
        tri = _small_polys(ink, 3, 4, 1.2 * K)
        ok = len(arrows) >= 2 and len(tri) >= 1 and not cross
        return ok, "耦合箭头=%d 三角=%d 跨隔离线=%d 隔离对=%.0f/%.0f" % (
            len(arrows), len(tri), len(cross), xa, xb)

    if kind == "OTA":
        tri_box = None
        for pts, _f in ink["polys"]:
            if not (4 <= len(pts) <= 6) or _dist(pts[0], pts[-1]) > 0.02 * K:
                continue
            x0, y0, x1, y1 = _poly_bbox(pts)
            if x1 - x0 > 1.2 * K and y1 - y0 > 1.2 * K:
                tri_box = (x0, y0, x1, y1)
                break
        if not tri_box:
            return False, "无三角轮廓"
        x0, _y0, x1, _y1 = tri_box
        arrows = [p for p in _small_arrows(ink, K)
                  if _poly_bbox(p)[0] > x0 + 0.5 * (x1 - x0)]
        txt = _texts_join(svg_texts)
        has_gm = "gm" in txt or ("g" in txt and "m" in txt)
        return (len(arrows) >= 1 and has_gm), \
            "输出箭羽=%d gm文本=%s" % (len(arrows), has_gm)

    if kind == "HALL":
        rects = _rect_polys(ink, K, min_w=0.8, min_h=0.35, min_aspect=1.3)
        hit = 0
        for box, _pts in rects:
            for t, tx, ty in (svg_texts or []):
                if t.strip() in ("H", "HALL") \
                        and box[0] - 0.03 * K <= tx <= box[2] + 0.03 * K \
                        and box[1] - 0.03 * K <= ty <= box[3] + 0.03 * K:
                    hit += 1
        return hit >= 1, "矩形=%d 内部H文本=%d" % (len(rects), hit)

    if kind == "RELAY":
        rects = _rect_polys(ink, K, min_w=0.3, min_h=0.6, min_aspect=1.5)
        # 机械联动必须是虚线：吃 SVG 的 stroke-dasharray 与虚线路径几何
        dash_polys = ink.get("dash_polys") or []
        if not dash_polys:
            return False, "无虚线机械联动"
        db = _poly_bbox([p for pts, _f in dash_polys for p in pts])
        # 线圈：与虚线相邻的竖长矩形（宿主电阻盒离得远，不计）
        coil = 0
        for box, _pts in rects:
            bx0, by0, bx1, by1 = box
            dx = max(db[0] - bx1, bx0 - db[2], 0.0)
            dy = max(db[1] - by1, by0 - db[3], 0.0)
            if (dx * dx + dy * dy) ** 0.5 < 1.0 * K:
                coil += 1
        slants = _slanted(ink, K, 0.10, 0.85, 15, 78)
        ok = coil >= 1 and len(slants) >= 2
        return ok, "线圈矩形=%d 虚线路径=%d 斜触片=%d" % (
            coil, len(dash_polys), len(slants))

    if kind == "RESONATOR":
        # 极板可能竖放也可能随器件 orient 旋转成横放：两个方向都算。
        plates_v = [(x, hi - lo, True) for x, lo, hi in _vsegs(ink)
                    if 0.4 * K < (hi - lo) < 0.8 * K]
        plates_h = [(y, x1 - x0, False) for y, x0, x1 in _hsegs(ink)
                    if 0.4 * K < (x1 - x0) < 0.8 * K]
        for plates, vertical in ((plates_v, True), (plates_h, False)):
            pair = None
            for i in range(len(plates)):
                for j in range(i + 1, len(plates)):
                    if 0.3 * K < abs(plates[i][0] - plates[j][0]) < 0.6 * K:
                        pair = tuple(sorted((plates[i][0], plates[j][0])))
                        break
                if pair:
                    break
            if not pair:
                continue
            a, b = pair
            mid = 0
            for pts, _f in ink["polys"]:
                if not (4 <= len(pts) <= 6):
                    continue
                x0, y0, x1, y1 = _poly_bbox(pts)
                w, h = x1 - x0, y1 - y0
                if vertical:
                    ok_mid = x0 > a and x1 < b and w > 1.2 * h and w > 0.15 * K
                else:
                    ok_mid = y0 > a and y1 < b and h > 1.2 * w and h > 0.15 * K
                if ok_mid:
                    mid += 1
            if mid >= 1:
                return True, "极板对=%.0f/%.0f 中间压电片=%d" % (a, b, mid)
        return False, "无极板对或中间压电片"

    if kind in ("MOTOR", "STEPPER"):
        chosen = None
        for (cxy, r, _pts, _f) in _circles_of(ink):
            if not (0.30 * K < r < 0.52 * K):
                continue
            for t, tx, ty in (svg_texts or []):
                if t.strip() == "M" and _dist((tx, ty), cxy) <= r:
                    chosen = (cxy, r)
                    break
            if chosen:
                break
        if not chosen:
            return False, "无「圆+M」字形"
        (ccx, ccy), r = chosen
        if kind == "MOTOR":
            arrows = [p for p in _filled_arrowheads(ink)
                      if all(_dist(q, (ccx, ccy)) <= r for q in p)]
            chords = [s for s in ink["segs"]
                      if all(_dist(q, (ccx, ccy)) <= r for q in s)
                      and _seg_len(s) > 1.5 * r]
            ok = not arrows and not chords
            return ok, "圆内箭头=%d 穿心弦=%d" % (len(arrows), len(chords))
        steps = [s for s in _hsegs(ink)
                 if _seg_len(((s[1], s[0]), (s[2], s[0]))) < 0.25 * K
                 and s[0] > ccy and abs((s[1] + s[2]) / 2.0 - ccx) < r]
        return len(steps) >= 2, "圆内阶梯短横=%d" % len(steps)

    if kind == "THERMISTOR":
        rects = _rect_polys(ink, K, min_w=0.25, min_h=0.12, min_aspect=1.8)
        diag = 0
        for _box, _pts in rects:
            x0, y0, x1, y1 = _box
            for a, b, ln, _ang in _slanted(ink, K, 0.6, 1.2, 20, 70):
                mx, my = (a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0
                if x0 - 2 <= mx <= x1 + 2 and y0 - 2 <= my <= y1 + 2:
                    diag += 1
                    break
        txt = _texts_join(svg_texts)
        has_t = ("t" in txt) or ("°" in txt)
        return (diag >= 1 and has_t), "斜穿方框=%d 温度文本=%s" % (diag, has_t)

    # ---- v1.8.6 附带 8 类常用符号 ----
    if kind == "BATTERY":
        # 极板随器件 orient 旋转：竖放时是竖线，横放时是横线——两种都认。
        plates = [s[2] - s[1] for s in _vsegs(ink)] + \
                 [s[2] - s[1] for s in _hsegs(ink)]
        long_plates = [p for p in plates if 0.5 * K < p < 0.7 * K]
        short_plates = [p for p in plates if 0.22 * K < p < 0.4 * K]
        return len(long_plates) >= 3 and len(short_plates) >= 3, \
            "长极板=%d 短极板=%d" % (len(long_plates), len(short_plates))

    if kind in ("SPEAKER", "MIC"):
        # 声波弧随 orient 旋转：细长弧（竖放）或扁弧（横放）都算
        arcs = []
        for pts, _f in ink["polys"]:
            if not (8 <= len(pts) <= 30):
                continue
            x0, y0, x1, y1 = _poly_bbox(pts)
            w, h = x1 - x0, y1 - y0
            tall = 0.08 * K < w < 0.45 * K and 0.2 * K < h < 0.75 * K and w < 0.75 * h
            flat = 0.2 * K < w < 0.75 * K and 0.02 * K < h < 0.12 * K and h < 0.75 * w
            if tall or flat:
                arcs.append(pts)
        if kind == "SPEAKER":
            cone = 0
            for pts, _f in ink["polys"]:
                if not (6 <= len(pts) <= 8):
                    continue
                x0, y0, x1, y1 = _poly_bbox(pts)
                w, h = x1 - x0, y1 - y0
                if max(w, h) > 0.5 * K and min(w, h) > 0.35 * K:
                    cone += 1
            return (cone >= 1 and len(arcs) >= 2), \
                "锥盆=%d 声波弧=%d" % (cone, len(arcs))
        mic_circle = [c for c in _circles_of(ink) if 0.15 * K < c[1] < 0.32 * K]
        return (len(mic_circle) >= 1 and len(arcs) >= 2), \
            "话筒圆=%d 声波弧=%d" % (len(mic_circle), len(arcs))

    if kind == "PHOTORESISTOR":
        rects = _rect_polys(ink, K, min_w=0.25, min_h=0.12, min_aspect=1.8)
        near = 0
        for box, _pts in rects:
            for p in _small_arrows(ink, K, 0.25):
                px0, py0, px1, py1 = _poly_bbox(p)
                cx, cy = (px0 + px1) / 2.0, (py0 + py1) / 2.0
                if box[0] - 0.6 * K < cx < box[2] + 0.6 * K \
                        and box[1] - 0.6 * K < cy < box[3] + 0.6 * K:
                    near += 1
            if near:
                break
        return near >= 2, "方框=%d 入射箭头=%d" % (len(rects), near)

    if kind == "THERMOCOUPLE":
        slants = _slanted(ink, K, 0.12, 0.7, 15, 78)
        if len(slants) < 4:
            return False, "斜导体=%d（需≥4）" % len(slants)
        xs = [p[0] for _a, _b, _l, _g in slants for p in (_a, _b)]
        ys = [p[1] for _a, _b, _l, _g in slants for p in (_a, _b)]
        box = (min(xs), min(ys), max(xs), max(ys))
        # 热端结点 = 斜导体包围盒内的实心小多边形（菱形/圆点）
        dots = [p for p in _filled_arrowheads(ink)
                if max(_poly_bbox(p)[2] - _poly_bbox(p)[0],
                       _poly_bbox(p)[3] - _poly_bbox(p)[1]) < 0.2 * K
                and box[0] - 0.1 * K <= (_poly_bbox(p)[0] + _poly_bbox(p)[2]) / 2.0 <= box[2] + 0.1 * K
                and box[1] - 0.1 * K <= (_poly_bbox(p)[1] + _poly_bbox(p)[3]) / 2.0 <= box[3] + 0.1 * K]
        return len(dots) >= 1, "斜导体=%d 热端结点=%d" % (len(slants), len(dots))

    if kind == "SPARK_GAP":
        tris = _small_polys(ink, 3, 4, 0.8 * K)
        pairs = 0
        for i in range(len(tris)):
            b1 = _poly_bbox(tris[i])
            for j in range(i + 1, len(tris)):
                b2 = _poly_bbox(tris[j])
                # 沿 x 或沿 y 分离都算（符号随 orient 旋转）
                for axis in (0, 1):
                    lo, hi = (b1, b2) if b1[axis] < b2[axis] else (b2, b1)
                    gap = hi[axis] - lo[axis + 2]
                    perp = 1 - axis
                    ov = min(lo[perp + 2], hi[perp + 2]) - max(lo[perp], hi[perp])
                    size = min(lo[perp + 2] - lo[perp], hi[perp + 2] - hi[perp])
                    if -0.02 * K < gap < 0.2 * K and ov > 0.5 * size:
                        pairs += 1
                        break
        return pairs >= 1, "对顶三角对=%d" % pairs

    if kind == "DELAY_LINE":
        for box, _pts in _rect_polys(ink, K, min_w=0.25, min_h=0.15, min_aspect=1.1):
            segs = []
            for y, x0, x1 in _hsegs(ink):
                if 0.12 * K < (x1 - x0) < 0.35 * K \
                        and box[0] < (x0 + x1) / 2.0 < box[2] and box[1] < y < box[3]:
                    segs.append(("h", y))
            for x, lo, hi in _vsegs(ink):
                if 0.12 * K < (hi - lo) < 0.35 * K \
                        and box[0] < x < box[2] and box[1] < (lo + hi) / 2.0 < box[3]:
                    segs.append(("v", x))
            axis_h = [p for kk, p in segs if kk == "h"]
            axis_v = [p for kk, p in segs if kk == "v"]
            for axis in (axis_h, axis_v):
                if len(axis) >= 2 and len({round(p, 1) for p in axis}) >= 2:
                    return True, "方框内阶梯段=%d/%d层" % (
                        len(axis), len({round(p, 1) for p in axis}))
        return False, "方框内无阶跃波形"

    if kind == "ATTENUATOR":
        for box, _pts in _rect_polys(ink, K, min_w=0.25, min_h=0.15, min_aspect=1.1):
            sl = [s for s in _slanted(ink, K, 0.15, 0.55, 15, 78)
                  if box[0] < (s[0][0] + s[1][0]) / 2.0 < box[2]
                  and box[1] < (s[0][1] + s[1][1]) / 2.0 < box[3]]
            ar = []
            for p in _small_arrows(ink, K, 0.25):
                pb = _poly_bbox(p)
                if box[0] - 1 < (pb[0] + pb[2]) / 2.0 < box[2] + 1 \
                        and box[1] - 1 < (pb[1] + pb[3]) / 2.0 < box[3] + 1:
                    ar.append(p)
            if sl and ar:
                return True, "框内斜杆=%d 衰减箭头=%d" % (len(sl), len(ar))
        return False, "框内无衰减箭头"

    return True, "（该类无专属形状判据，走 S2/目检）"


def run_s0():
    """S0 结构断言。"""
    drawable = [k for k in sym.REGISTRY if k not in sym.P1_SLOTS]
    check("S0 可绘类 ≥70（不含 Port/ground/Rail）",
          len([k for k in drawable if k not in ("Port", "ground", "Rail")]) >= 70,
          "%d 可绘" % len(drawable))
    bad = []
    for kind in drawable:
        try:
            for d in sym.pin_defs(kind):
                if d["etype"] not in sym.ETYPE_VALUES:
                    bad.append("%s/%s etype 越界" % (kind, d["name"]))
                for f in d["flags"]:
                    if f not in sym.FLAG_VALUES:
                        bad.append("%s/%s flag 越界" % (kind, d["name"]))
        except Exception as exc:
            bad.append("%s pin_defs 异常 %s" % (kind, exc))
    check("S0 每引脚 etype 六值内", not bad, "; ".join(bad[:3]))
    miss_ref = [k for k in drawable if not sym.STD_REF.get(k)]
    miss_zh = [k for k in drawable if not sym.BRIEF_ZH.get(k)]
    check("S0 STD_REF 全覆盖", not miss_ref, str(miss_ref[:4]))
    check("S0 BRIEF_ZH 全覆盖", not miss_zh, str(miss_zh[:4]))
    # 校样格位与规范表行数
    ok_json, cells = True, []
    try:
        with open("docs/symbols-sheet.json", encoding="utf-8") as fh:
            data = json.load(fh)
        cells = data["cells"]
        if cells and cells[-1]["kind"] != drawable[-1] and len(cells) != len(drawable):
            ok_json = False
    except Exception as exc:
        ok_json = False
        cells = []
    check("S0 校样清单覆盖全部可绘类", ok_json and len(cells) == len(drawable),
          "%d/%d" % (len(cells), len(drawable)))
    slots = {(c["col"], c["row"]) for c in cells}
    check("S0 校样格位唯一", len(slots) == len(cells))
    doc = ""
    if os.path.isfile("docs/schematic-symbols.md"):
        with open("docs/schematic-symbols.md", encoding="utf-8") as fh:
            doc = fh.read()
    sec = doc[doc.index("## 1. 主表"):]
    cut = sec.find(chr(10) + "## 2.")
    if cut > 0:
        sec = sec[:cut]
    rows = len(re.findall(r"^\|\s*`?[A-Za-z_][A-Za-z0-9_]*`?\s*\|", sec, re.M))
    check("S0 规范表行数=注册表键数", rows == len(sym.REGISTRY),
          "文档行 %d / 键 %d" % (rows, len(sym.REGISTRY)))
    # §3.6-1 导入期校验自证：缺 etype 的符号不许注册。
    # 修复注：旧 finally 用 setdefault(kind, []) "恢复"——_validate_registry
    # 只读不回填，清空后全表变空引脚表，S1 起 pin-flags 端子标记
    # （NAND/NOR/XNOR/NOT 反相泡、DFF clk 三角、qn 反相圆）静默消失——
    # S0 给 S1/S2/S3 投毒（S2 的 AND≡NAND 字节同图即泡没画的证据）。
    saved_pins = dict(sym._PIN_DEFS)
    try:
        sym._PIN_DEFS.clear()
        sym._validate_registry()
        check("S0 导入期校验有牙（清空后必须 raise）", False, "未抛")
    except ImportError:
        check("S0 导入期校验有牙（清空后必须 raise）", True)
    finally:
        sym._PIN_DEFS.clear()
        sym._PIN_DEFS.update(saved_pins)


def run_s1():
    """S1 形状断言：standalone 渲染 → SVG 墨迹 + PDF 文本层。"""
    kinds = [k for k in sym.REGISTRY if k not in sym.P1_SLOTS]
    os.makedirs(OUT, exist_ok=True)
    red_first = []
    texts = _batch_pdf_text()
    for kind in kinds:
        try:
            png, backend = sheet_mod.render_cell(kind, OUT)
            svg = png[:-4] + ".svg"
            ink = parse_ink(svg)
            # 校样页过 scalebox 校准（实测 0.61~1.49）：K = 1cm 的实际 pt 数
            K = 28.35 * (ink.get("scale") or 1.0)
            ok, note = s1_pred(kind, ink, texts.get(kind, ""), K,
                               parse_svg_texts(svg))
            check("S1 %s %s" % (kind, backend), ok, note)
            if not ok:
                red_first.append(kind)
        except Exception as exc:
            check("S1 %s" % kind, False,
                  "%s: %s" % (type(exc).__name__, str(exc)[:60]))
    REDLOG.append(("S1-red", red_first))
    return red_first


# 文本类判据涉及的键（s1_pred 中读 pdf_text 的全部 kind）
_TEXT_KINDS = ["AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
               "DLatch", "COUNTER", "RAM", "MEM", "JKFF", "Sum", "FA"]
_BATCH_TEXT = {}


def _batch_pdf_text():
    """文本类判据的 PDF 文本层 —— 88 类各自 compile_tex（每类 1–2 回合编译）
    是门耗时 25 分钟的主根因；改为 15 类一文档一次编译，类间插
    GATEKIND-<kind> 哨兵，按哨兵切分。语义不变：仍是产品链发射 →
    tectonic → PDF 文本层；编译失败必须抛（不许静默空文本假绿/假红）。
    """
    if _BATCH_TEXT:
        return _BATCH_TEXT
    bodies = []
    for kind in _TEXT_KINDS:
        spec = sheet_mod._spec_for(kind)
        elements = v2mod.parse_netlist(spec)
        markers = [e for e in elements if e.get("marker")]
        elements = [e for e in elements if not e.get("marker")]
        import schematic_grid as grid
        drawing = grid.embed(elements, spec, pitch=2.0)
        drawing["markers"] = markers
        tex = tikz_emit.emit_tikz(drawing, spec)
        body = tex[tex.index("\\scalebox"):tex.index("\\end{document}")].rstrip()
        bodies.append("GATEKIND-%s\\par\n%s" % (kind, body))
    doc = ("\\documentclass[11pt]{article}\n"
           "\\usepackage[european]{circuitikz}\n"
           "\\usepackage[margin=1cm]{geometry}\n"
           "\\pagestyle{empty}\n"
           "\\begin{document}\n" + "\n\n".join(bodies) + "\n\\end{document}\n")
    from tikz_toolchain import (_import_pymupdf, _run_engine, _write_text_file,
                                find_tectonic, find_tex_cache)
    engine, cache = find_tectonic(), find_tex_cache()
    if not engine["path"] or not cache["path"]:
        raise RuntimeError("tectonic/TeX 缓存不可用——批量文本 PDF 无法编译")
    workdir = os.path.join(ROOT, "tools", "tex-cache", "tmp", "v176-gate-text")
    os.makedirs(workdir, exist_ok=True)
    _write_text_file(workdir, "gate-text-batch", ".tex", doc)
    ok, log = _run_engine(engine["path"], cache["path"], "gate-text-batch.tex",
                          workdir, True)
    if not ok:
        ok, log = _run_engine(engine["path"], cache["path"],
                              "gate-text-batch.tex", workdir, False)
    if not ok:
        raise RuntimeError("批量文本 PDF 编译失败：%s" % log[-200:])
    pymupdf = _import_pymupdf()
    with pymupdf.open(os.path.join(workdir, "gate-text-batch.pdf")) as d:
        full = "\n".join(pg.get_text() for pg in d)
    parts = re.split(r"GATEKIND-([A-Za-z_0-9]+)", full)
    for kind, text in zip(parts[1::2], parts[2::2]):
        _BATCH_TEXT[kind] = text
    missing = [k for k in _TEXT_KINDS if k not in _BATCH_TEXT]
    if missing:
        raise RuntimeError("批量文本缺哨兵段：%s" % missing)
    return _BATCH_TEXT


# ---------------------------------------------------------------------------
# S2 易混组清单（组内最差对逐组报告；判据统一走 S2_FLOOR 同图下限）
# ---------------------------------------------------------------------------
CONFUSION_GROUPS = [
    ("源组", ["V", "VAC", "I"]),
    ("二极管族", ["D", "D_zener", "D_schottky", "D_led", "D_var", "D_photo",
               "D_tvs", "DIAC"]),
    ("MOS 族", ["M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d", "J_njfet",
              "J_pjfet", "IGBT", "Q_photo"]),
    ("受控源四分", ["E", "F", "G", "H"]),
    ("电容族", ["C", "C_pol", "XTAL"]),
    ("电感/磁芯", ["L", "L_var", "L_core", "TRANSFORMER_RF"]),
]


def _thumb(png):
    """96×96 符号缩略图。裁剪优先级：
    1. 门类：SVG 里**画出的矩形门体**（IEC 校样格）bbox + pad——block_borders
       是 2×7 大块，96px 缩略后输出反相泡只剩 1px（AND/NAND 实测 0.000）；
    2. geom bodies 的**被测符号**矩形（纯 rect body；剔除含宿主
       V1/R1/R2/RL 引脚质心的 body——校样格的宿主占版面主导，整格对比
       会把两张几乎全白的图判成"相似"）；
    3. 块类（bodies 全是 glyph dict）：block_borders[0].rect（含端子边沿，
       反相泡画在边上，pad 必须盖住）；
    4. 回退：整页墨迹 bbox（marker/ground 类——不在易混组，只受全局
       同图下限约束）。
    旧实现整页直压 96×96 且裁剪被 `if False` 禁用——六组全部假红。
    """
    from PIL import ImageChops
    im = Image.open(png).convert("L")
    pt2px = 600.0 / 72.0
    rect = None
    kind = os.path.splitext(os.path.basename(png))[0]
    if kind in ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER"):
        try:
            import digital_ink
            rs = digital_ink.parse_rects(os.path.splitext(png)[0] + ".svg")
            if rs:
                rect = max(rs, key=lambda r: (r[2] - r[0]) * (r[3] - r[1]))
        except Exception:
            rect = None
    gpath = png[:-4] + ".geom.json"
    if rect is None and os.path.isfile(gpath):
        with open(gpath, encoding="utf-8") as fh:
            g = json.load(fh)
        by_dev = {}
        for p in (g.get("pins") or []):
            by_dev.setdefault(str(p.get("name")), []).append((p["x"], p["y"]))
        cent = [(sum(x for x, _ in v) / len(v), sum(y for _, y in v) / len(v))
                for n, v in by_dev.items() if n in ("V1", "R1", "R2", "RL")]
        tested = []
        for r in (g.get("bodies") or []):
            if isinstance(r, dict):
                continue  # glyph rect 不含块外沿（泡在边上）→ 块类走 borders
            x, y, w, h = r
            cx, cy = x + w / 2.0, y + h / 2.0
            if any(abs(cx - hx) <= w / 2.0 + 2.0 and abs(cy - hy) <= h / 2.0 + 2.0
                   for hx, hy in cent):
                continue  # 宿主体
            tested.append(r)
        if tested:
            rect = (min(r[0] for r in tested), min(r[1] for r in tested),
                    max(r[0] + r[2] for r in tested),
                    max(r[1] + r[3] for r in tested))
        elif g.get("block_borders"):
            b = g["block_borders"][0]["rect"]
            rect = (b[0], b[1], b[0] + b[2], b[1] + b[3])
    if rect is not None:
        # 门类的输出泡在 IEC 矩形外侧 ~7pt；pad 12 会把它切掉（AND/NAND
        # 缩略图 0.000 的根因），门类用 40pt。
        pad = 40.0 if kind in ("AND", "NAND", "OR", "NOR", "XOR", "XNOR",
                               "NOT", "BUFFER") else 12.0
        x0, y0, x1, y1 = rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad
        box = (int(max(0, x0 * pt2px)), int(max(0, y0 * pt2px)),
               int(min(im.width, x1 * pt2px)), int(min(im.height, y1 * pt2px)))
        if box[2] - box[0] >= 8 and box[3] - box[1] >= 8:
            im = im.crop(box)
        else:
            rect = None  # 退化矩形 → 回退
    if rect is None:
        bg = Image.new(im.mode, im.size, 255)
        box = ImageChops.difference(im, bg).getbbox()
        if box:
            x0, y0, x1, y1 = box
            pad = 8
            im = im.crop((max(0, x0 - pad), max(0, y0 - pad),
                          min(im.width, x1 + pad), min(im.height, y1 + pad)))
    im = im.resize((96, 96), Image.LANCZOS)
    return list(im.getdata())


def ImageChops_diff(a, b):
    from PIL import ImageChops
    return ImageChops.difference(a, b)


# ---------------------------------------------------------------------------
# S2 不混淆：96×96 符号级位图两两差异度。
# 口径修订（实测定标）：原判据"组内不得高于组外中位数"对**合法相似族**
# 不可达——MOS n/p 符号级仅箭头方向异（实测 0.11）、E/H 菱形受控源本体
# 仅差控制端箭头与极性数（实测 0.03）、AND/NAND 仅差输出反相泡（0.04），
# GB/T 本就如此画。改判"同图事故"：全对差异 ≥ S2_FLOOR——0=字节同图
# （I≡V 假宿主事故实测 0.0000），最小合法差异 0.03（E/H），下限居中。
# 声明同形的键对豁免（_BLOCK_MARK_TEX：MEM/RAM 同发 "RAM"，§3.5 表）。
# ---------------------------------------------------------------------------
S2_FLOOR = 0.015


def _declared_same_pair(a, b):
    """注册口径就画成一模一样的键对（豁免同图断言）。"""
    marks = getattr(tikz_emit, "_BLOCK_MARK_TEX", {})
    ma, mb = marks.get(a.upper()), marks.get(b.upper())
    return bool(ma) and ma == mb


def run_s2():
    kinds = [k for k in sym.REGISTRY if k not in sym.P1_SLOTS]
    thumbs = {}
    for kind in kinds:
        png = os.path.join(OUT, kind + ".png")
        if os.path.isfile(png):
            thumbs[kind] = _thumb(png)
    pairs = {}
    keys = sorted(thumbs)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = thumbs[keys[i]], thumbs[keys[j]]
            diff = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
            pairs[(keys[i], keys[j])] = diff
    for gname, members in CONFUSION_GROUPS:
        members = [m for m in members if m in thumbs]
        worst = None
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                key = (min(members[i], members[j]), max(members[i], members[j]))
                d = pairs.get(key)
                if d is not None and (worst is None or d < worst[1]):
                    worst = (key, d)
        ok = worst is not None and worst[1] >= S2_FLOOR
        check("S2 %s 组内最差对 ≥%.3f" % (gname, S2_FLOOR), ok,
              "%s=%.2f" % (worst[0], worst[1]))
    worst = None
    for key, d in pairs.items():
        if _declared_same_pair(*key):
            continue
        if worst is None or d < worst[1]:
            worst = (key, d)
    check("S2 全局最差对 ≥%.3f（无同图键对，声明同形豁免）" % S2_FLOOR,
          worst is not None and worst[1] >= S2_FLOOR,
          "%s=%.3f" % (worst[0], worst[1]))


# ---------------------------------------------------------------------------
# S3 变异自证：四条必须真红（红在对应判据）
# ---------------------------------------------------------------------------
def run_s3():
    os.makedirs(OUT, exist_ok=True)
    saved_to = dict(tikz_emit._TO_MAP)

    def render_pred(kind):
        png, _b = sheet_mod.render_cell(kind, OUT)
        svg = png[:-4] + ".svg"
        ink = parse_ink(svg)
        return s1_pred(kind, ink, _batch_pdf_text().get(kind, ""),
                       28.35 * (ink.get("scale") or 1.0), parse_svg_texts(svg))

    # MUT-S1：I 的箭头删掉（isource=圆内横杠，即"无箭头"回归形态）
    tikz_emit._TO_MAP["I"] = "isource"
    ok, note = render_pred("I")
    tikz_emit._TO_MAP.clear()
    tikz_emit._TO_MAP.update(saved_to)
    expect_red("S3 MUT-S1 删 I 箭头 → S1 红", ok)

    # MUT-S2：D 改实心（american diode 为实心三角）
    try:
        tikz_emit._TO_MAP["D"] = "american diode"
        ok, note = render_pred("D")
    except Exception:
        ok, note = False, "american diode 不可用"
    finally:
        tikz_emit._TO_MAP.clear()
        tikz_emit._TO_MAP.update(saved_to)
    expect_red("S3 MUT-S2 D 实心 → S1 红", ok)

    # MUT-S3：AND 换回美式 D 形盾（american and port，保留 draw）。
    # 修复注（两处假变异）：旧实现 patch tikz_emit.emit_tikz——
    # schematic_tikz 以 `from tikz_emit import emit_tikz` 持有自己的引用，
    # 补丁从未生效（run3 的"真红"是端口圆假阳性巧合）；替换串又吞掉
    # draw，体根本不画。两处都修：patch 产品引用 schematic_tikz.emit_tikz；
    # 替换保留 draw。盾形弧被 pymupdf 展成短段链，由 _curved_body 咬合。
    orig_emit = schematic_tikz.emit_tikz

    def ansi_emit(drawing, spec=None, faults=None):
        tex = orig_emit(drawing, spec, faults)
        return tex.replace("rectangle, draw,", "american and port, draw,")
    schematic_tikz.emit_tikz = ansi_emit
    try:
        png, _b = sheet_mod.render_cell("AND", OUT)
        ink = parse_ink(png[:-4] + ".svg")
        ok, note = s1_pred("AND", ink, _batch_pdf_text().get("AND", ""),
                           28.35 * (ink.get("scale") or 1.0))
    except Exception as exc:
        ok, note = False, str(exc)[:50]
    finally:
        schematic_tikz.emit_tikz = orig_emit
    expect_red("S3 MUT-S3 AND→美式盾形 → S1 红", ok)

    # MUT-S4：V 冒充电流源（圆+箭头）→ S1(V) 红
    tikz_emit._TO_MAP["V"] = "dcisource"
    try:
        ok, note = render_pred("V")
    finally:
        tikz_emit._TO_MAP.clear()
        tikz_emit._TO_MAP.update(saved_to)
    expect_red("S3 MUT-S4 V→圆箭头 → S1 红", ok)

    # MUT-S5：删掉晶体管国标外圆（\draw ... circle (0.5);）→ S1(Q_npn) 红。
    # v1.7.8 A3：外圆是 62ebcbd 产品补的，旧门不测——谁删了这行 107 项照样
    # 全绿。patch 产品引用 schematic_tikz.emit_tikz（v1.7.6 §7.4 的教训：
    # patch tikz_emit.emit_tikz 无效——schematic_tikz 持有自己的引用）。
    orig_emit_s5 = schematic_tikz.emit_tikz

    def nocircle_emit(drawing, spec=None, faults=None):
        tex = orig_emit_s5(drawing, spec, faults)
        return re.sub(r"  \\draw \([-0-9.]+, [-0-9.]+\) circle \(0\.5\);\s*",
                      "", tex)
    schematic_tikz.emit_tikz = nocircle_emit
    try:
        ok, note = render_pred("Q_npn")
    finally:
        schematic_tikz.emit_tikz = orig_emit_s5
    expect_red("S3 MUT-S5 删外圆 → S1(Q_npn) 红", ok)

    # ------------------------------------------------------------------
    # v1.8.6：八类 P1 + 八类常用符号的变异（先红后绿；全部走渲染产物）
    # ------------------------------------------------------------------
    def mrun(kind, painter):
        saved = sym.REGISTRY[kind].painter
        sym.REGISTRY[kind].painter = painter
        try:
            return render_pred(kind)[0]
        finally:
            sym.REGISTRY[kind].painter = saved

    def mut_opto(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._line(ax, -0.95, 0.3, -0.58, 0.3, c, lw)
        sym._poly(ax, [(-0.86, 0.2), (-0.60, 0.2), (-0.73, 0.0),
                       (-0.86, 0.2)], c, lw)
        sym._line(ax, 0.16, -0.3, 0.16, 0.3, c, lw)
        sym._line(ax, 0.16, 0.1, 0.55, 0.35, c, lw)
        sym._line(ax, 0.16, -0.1, 0.55, -0.35, c, lw)
        sym._line(ax, 0.55, 0.35, 0.95, 0.35, c, lw)
        sym._line(ax, 0.55, -0.35, 0.95, -0.35, c, lw)

    expect_red("S3 MUT-P1 OPTO→LED+三极管并排（无耦合/隔离）→ S1 红",
               mrun("OPTO", mut_opto))

    def mut_motor(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._circle(ax, 0.0, 0.0, 0.42, c, lw)
        sym._line(ax, -0.5, 0.0, -0.42, 0.0, c, lw)
        sym._line(ax, 0.42, 0.0, 0.5, 0.0, c, lw)

    expect_red("S3 MUT-P2 MOTOR 去掉圆内 M → S1 红", mrun("MOTOR", mut_motor))
    expect_red("S3 MUT-P3 STEPPER 直接套 MOTOR 形状 → S1 红",
               mrun("STEPPER", sym.paint_motor))
    expect_red("S3 MUT-P4 RESONATOR 退化为 C（去中间压电片）→ S1 红",
               mrun("RESONATOR", sym.paint_capacitor))
    expect_red("S3 MUT-P5 THERMISTOR 去掉斜线（退化为 R）→ S1 红",
               mrun("THERMISTOR", sym.paint_resistor))

    def mut_relay_arcs(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        for idx in range(3):
            sym._arc(ax, -0.86 + 0.14 * idx, 0.0, 0.08, 0.5, 0, 180,
                     c, lw, samples=10)
        sym._line(ax, -1.0, 0.5, -0.95, 0.5, c, lw)
        sym._line(ax, -1.0, -0.5, -0.95, -0.5, c, lw)
        sym._dashed_line(ax, -0.55, 0.0, 0.55, 0.0, c, lw)
        sym._line(ax, 1.0, -0.5, 0.72, -0.5, c, lw)
        sym._line(ax, 0.72, -0.5, 0.95, 0.14, c, lw)
        sym._line(ax, 1.0, 0.5, 0.98, 0.5, c, lw)
        sym._line(ax, 0.98, 0.5, 0.86, 0.38, c, lw)
        sym._line(ax, 1.0, 0.0, 0.94, 0.0, c, lw)
        sym._line(ax, 0.94, 0.0, 0.86, 0.14, c, lw)

    expect_red("S3 MUT-P6 RELAY 线圈改圆弧（电感画法）→ S1 红",
               mrun("RELAY", mut_relay_arcs))

    def mut_hall_ic(ax, style, params=None):
        c, lw, fs = style["color"], style["lw"], style["glyph_fs"]
        sym._poly(ax, [(-0.60, -0.35), (0.60, -0.35), (0.60, 0.35),
                       (-0.60, 0.35), (-0.60, -0.35)], c, lw)
        for yy, py in ((0.5, 0.35), (-0.5, -0.35)):
            sym._line(ax, -1.0, yy, -0.60, yy, c, lw)
            sym._line(ax, -0.60, yy, -0.60, py, c, lw)
            sym._line(ax, 0.60, py, 0.60, yy, c, lw)
            sym._line(ax, 0.60, yy, 1.0, yy, c, lw)
        sym._text(ax, 0.0, 0.0, "IC", c, fs * 0.75)

    expect_red("S3 MUT-P7 HALL 改成 IC_block（去掉 H）→ S1 红",
               mrun("HALL", mut_hall_ic))

    def mut_opto_short(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym.paint_opto(ax, style, params)
        sym._line(ax, -1.0, 0.0, 1.0, 0.0, c, lw)

    expect_red("S3 MUT-P8 OPTO 隔离组被短接（跨隔离线加线）→ S1 红",
               mrun("OPTO", mut_opto_short))
    expect_red("S3 MUT-P9 RESONATOR 套 XTAL 形状 → S1 红",
               mrun("RESONATOR", sym.paint_xtal))
    expect_red("S3 MUT-P10 MOTOR 套独立电压源圆 → S1 红",
               mrun("MOTOR", sym.paint_source_v))

    expect_red("S3 MUT-X1 BATTERY→电容（单对极板）→ S1 红",
               mrun("BATTERY", sym.paint_capacitor))

    def mut_speaker(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._line(ax, -0.5, 0.0, -0.22, 0.0, c, lw)
        sym._line(ax, 0.22, 0.0, 0.5, 0.0, c, lw)
        sym._poly(ax, [(-0.22, -0.14), (-0.03, -0.14), (0.22, -0.36),
                       (0.22, 0.36), (-0.03, 0.14), (-0.22, 0.14),
                       (-0.22, -0.14)], c, lw)

    expect_red("S3 MUT-X2 SPEAKER 去掉声波弧 → S1 红",
               mrun("SPEAKER", mut_speaker))

    def mut_mic(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._line(ax, -0.5, 0.0, -0.24, 0.0, c, lw)
        sym._line(ax, 0.24, 0.0, 0.5, 0.0, c, lw)
        sym._circle(ax, 0.0, 0.0, 0.22, c, lw)
        sym._line(ax, 0.0, -0.22, 0.0, 0.22, c, lw)

    expect_red("S3 MUT-X3 MIC 去掉声波弧 → S1 红", mrun("MIC", mut_mic))
    expect_red("S3 MUT-X4 PHOTORESISTOR 去掉入射箭头 → S1 红",
               mrun("PHOTORESISTOR", sym.paint_resistor))

    def mut_thermocouple(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._line(ax, -0.5, 0.0, -0.30, 0.0, c, lw)
        sym._line(ax, -0.30, 0.0, -0.05, 0.22, c, lw)
        sym._line(ax, -0.30, 0.0, -0.05, -0.22, c, lw)
        sym._line(ax, -0.05, 0.22, 0.20, 0.0, c, lw)
        sym._line(ax, -0.05, -0.22, 0.20, 0.0, c, lw)
        sym._line(ax, 0.20, 0.0, 0.5, 0.0, c, lw)

    expect_red("S3 MUT-X5 THERMOCOUPLE 去掉热端结点 → S1 红",
               mrun("THERMOCOUPLE", mut_thermocouple))
    expect_red("S3 MUT-X6 SPARK_GAP 退化为开关（无对顶三角）→ S1 红",
               mrun("SPARK_GAP", sym.paint_switch))

    def mut_delay(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._poly(ax, [(-0.38, -0.22), (0.38, -0.22), (0.38, 0.22),
                       (-0.38, 0.22), (-0.38, -0.22)], c, lw)
        sym._line(ax, -0.5, 0.0, -0.38, 0.0, c, lw)
        sym._line(ax, 0.38, 0.0, 0.5, 0.0, c, lw)

    expect_red("S3 MUT-X7 DELAY_LINE 去掉阶跃波形 → S1 红",
               mrun("DELAY_LINE", mut_delay))

    def mut_attenuator(ax, style, params=None):
        c, lw = style["color"], style["lw"]
        sym._poly(ax, [(-0.38, -0.22), (0.38, -0.22), (0.38, 0.22),
                       (-0.38, 0.22), (-0.38, -0.22)], c, lw)
        sym._line(ax, -0.5, 0.0, -0.38, 0.0, c, lw)
        sym._line(ax, 0.38, 0.0, 0.5, 0.0, c, lw)
        sym._line(ax, -0.20, -0.12, 0.14, 0.10, c, lw)

    expect_red("S3 MUT-X8 ATTENUATOR 去掉衰减箭头 → S1 红",
               mrun("ATTENUATOR", mut_attenuator))


def main():
    run_s0()
    run_s1()
    run_s2()
    run_s3()
    print("\n%d 项检查，%d 项失败" % (CHECKS, len(FAILS)))
    if FAILS:
        print("失败：", FAILS)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
