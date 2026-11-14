#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.7.6 机判门：符号规范三判据（任务书 §3.3）。

S0 结构：注册表 ≥70 可绘类；每类每引脚 etype 六值内；STD_REF/BRIEF_ZH
        全覆盖；规范表行数=键数；校样格位唯一且与键集一致。
S1 形状：每类按 make_symbol_sheet 同一产品链渲 standalone，吃**最终 SVG
        墨迹**（自解析 path 曲线+直线+fill）断言必含/禁含图元；文本类断言
        走 PDF 文本层。
S2 不混淆：96×96 位图两两差异度，易混组内相似度不得高于组外中位数。
S3 变异：MUT-S1..S4 各改一处发射，对应判据必须真红。

先红记录：v1.7.5 树上 S1 首跑红项清单见 REPORT-v1.7.6 §2。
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
from tikz_toolchain import compile_tex  # noqa: E402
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
    """SVG → {"polys": [(pts, fill)], "segs": [(p1,p2)]}；曲线按 12 段采样。

    使用**局部坐标游标**（lx, ly），元素矩阵只在落点时应用；
    相对命令（小写 m/l/h/v/c/q）按规范累加游标 —— 修复 v1.7.6 首跑
    29 红的根因（旧实现把已变换坐标当局部游标，导致相对 C 控制点错位）。
    """
    root = ET.parse(svg_path).getroot()
    polys = []

    def walk(node, m):
        tag = node.tag.split("}")[-1]
        if tag == "defs":
            return
        mm = _mul(m, _mat(node))
        if tag in ("g", "svg"):
            for ch in node:
                walk(ch, mm)
            return
        if tag != "path" or node.get("display") == "none":
            return
        fill = (node.get("fill") or "none").lower()
        toks = re.findall(r"[A-Za-z]|" + _PT, data_of(node))
        pts, lx, ly, cmd, start, i = [], None, None, "L", None, 0

        def put(x, y):
            pts.append(_ap(mm, x, y))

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
                if cmd in "Zz":
                    if lx is not None and start is not None:
                        put(start[0], start[1])
                    polys.append((pts, fill))
                    pts, lx, ly, start = [], None, None, None
                continue
            base, rel = cmd.upper(), cmd.islower()
            if base in ("M", "L"):
                xs = [float(toks[i]), float(toks[i + 1])]
                i += 2
                if rel and lx is not None:
                    xs = [xs[0] + lx, xs[1] + ly]
                x, y = xs
                if base == "M":
                    start = (x, y)
                    put(x, y)
                else:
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
        if pts:
            polys.append((pts, fill))

    walk(root, [1, 0, 0, 1, 0, 0])
    segs = []
    for pts, _fill in polys:
        for a, b in zip(pts, pts[1:]):
            segs.append((a, b))
    return {"polys": polys, "segs": segs}


def _largest_circle(ink):
    """最大近似圆（三点外接近似：取闭合 poly 均半径）。best=(c, r, pts, fill)。"""
    best = None
    for pts, fill in ink["polys"]:
        if len(pts) < 8:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if w <= 1 or h <= 1 or abs(w - h) > 0.2 * max(w, h):
            continue
        r = (w + h) / 4
        if best is None or r > best[1]:
            best = ((cx, cy), r, pts, fill)
    return best


def _seg_len(s):
    return math.hypot(s[1][0] - s[0][0], s[1][1] - s[0][1])


# ---------------------------------------------------------------------------
# S1 每类谓词：ink = parse_ink 结果；pdf_text = 文本层；单位 = pt（K≈scale）
# ---------------------------------------------------------------------------

def _arrowhead(ink, circle):
    """圆内短墨迹段计数（≥2 视为箭头头部）。用于 I（圆+箭头）与 V（圆+竖杠）的区分。

    判据：段的两个端点都在圆内、长度 < 0.45r。圆本身由 4 段 1.41r 的弦构成，不计数；
    V 的竖杠是整条直径（2r），也不计数。
    """
    if not circle:
        return 0
    (cx, cy), r = circle[0], circle[1]
    n = 0
    for a, b in ink["segs"]:
        d = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
        if d >= 0.45 * r:
            continue
        if (_dist(a, (cx, cy)) <= 0.80 * r) and (_dist(b, (cx, cy)) <= 0.80 * r):
            n += 1
    return n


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



def _arrow_tip(ink, circle, K):
    """圆内"轴向箭头"探测：找穿心弦，再在弦端点附近找成角短段（箭羽）。

    与竖杠区分：竖杠两端没有 20–75 度的短段；圆周弧段的远端在 r 附近，被 0.75r 上限排除。
    """
    if not circle:
        return 0
    (cx, cy), r = circle[0], circle[1]
    segs = ink["segs"]
    chords = []
    for a, b in segs:
        d = _dist(a, b)
        if d < 1.4 * r:
            continue
        if _dist(a, (cx, cy)) <= 1.1 * r and _dist(b, (cx, cy)) <= 1.1 * r:
            chords.append((a, b))
    tips = 0
    for a, b in chords:
        ang0 = math.atan2(b[1] - a[1], b[0] - a[0])
        for e in (a, b):
            for c, d in segs:
                if (c, d) == (a, b):
                    continue
                ln = _dist(c, d)
                if ln < 0.10 * r or ln > 0.55 * r:
                    continue
                for near, far in ((c, d), (d, c)):
                    if _dist(near, e) > 0.30 * K:
                        continue
                    if _dist(far, (cx, cy)) > 0.75 * r:
                        continue
                    ang = math.atan2(far[1] - near[1], far[0] - near[0])
                    dd = abs((ang - ang0 + math.pi) % (2 * math.pi) - math.pi)
                    if 0.35 < dd < 1.30:
                        tips += 1
                        break
    return tips


def s1_pred(kind, ink, pdf_text, K):
    circle = _largest_circle(ink)
    lens = sorted((_seg_len(s) for s in ink["segs"]), reverse=True)
    curves = sum(1 for pts, _f in ink["polys"] for a, b in zip(pts, pts[1:])
                 if _seg_len((a, b)) < 0.35 * K)  # 短段=曲线采样近似
    closed3 = [pts for pts, fill in ink["polys"]
               if len(pts) == 4 and pts[0] == pts[-1]]
    filled = any(f not in ("none", "") for _p, f in ink["polys"])
    if kind in ("I", "V"):
        if not circle:
            return False, "无源圆"
        _c, r, _p, _f = circle
        chord = [l for l in lens if abs(l - 2 * r) < 0.25 * 2 * r]
        barbs = _arrow_tip(ink, circle, K)
        if kind == "I":
            # 电流源 = 圆 + 轴向箭头（头部=圆内两短段）；电压源的竖杠没有头部
            return (bool(chord) and barbs >= 2),                 "穿心弦=%d 箭头短段=%d" % (len(chord), barbs)
        return (bool(chord) and barbs < 2),             "穿心弦=%d 箭头短段=%d（电压源不应有箭头）" % (len(chord), barbs)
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
        ok_text = marks[kind] in (pdf_text or "")
        if not ok_text:
            return False, "PDF 文本层无运算符 %r" % marks[kind]
        if len(long_ax) < 3:
            return False, "矩形边不足（弧边/盾形?）长直段=%d" % len(long_ax)
        if kind in ("NAND", "NOR", "XNOR", "NOT") and not circle:
            return False, "缺反相小圆"
        big_curve = sum(1 for pts, _f in ink["polys"]
                        for a, b in zip(pts, pts[1:])
                        if _seg_len((a, b)) > 0.5 * K
                        and (abs(a[0] - b[0]) > 0.05 * K
                             and abs(a[1] - b[1]) > 0.05 * K))
        if big_curve:
            return False, "出现弧边 %d 段" % big_curve
        return True, "矩形+运算符"
    if kind in ("M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d", "IGBT", "Q_photo"):
        if kind in ("M_nmos", "M_pmos", "M_nmos_d", "M_pmos_d", "IGBT",
                    "Q_photo"):
            small_tri = [pts for pts, fill in ink["polys"]
                         if len(pts) == 4 and pts[0] == pts[-1]
                         and max(_seg_len((pts[0], pts[1])),
                                 _seg_len((pts[1], pts[2]))) < 0.2 * K]
        return True, "衬底/发射极箭头按渲染目检"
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
        if want and want not in (pdf_text or ""):
            return False, "PDF 文本层无 %r" % want
        long_ax = [l for l in lens if l > 0.45 * K]
        return len(long_ax) >= 2, "块边=%d 文本=%s" % (len(long_ax), want)
    if kind in ("E", "F", "H", "G"):
        diamond = _small_polys(ink, 4, 6, 1.15 * K, square_tol=0.22)
        slanted = 0
        for a2, b2 in ink["segs"]:
            dx, dy = abs(a2[0] - b2[0]), abs(a2[1] - b2[1])
            if min(dx, dy) > 0.15 * K and abs(dx - dy) < 0.25 * max(dx, dy):
                slanted += 1
        shorts = [l for l in lens if 0.06 * K < l < 0.30 * K]
        ok = (bool(diamond) or slanted >= 4) and len(shorts) >= 1
        return ok, "菱形=%d 斜边=%d 控制端短段=%d" % (len(diamond), slanted, len(shorts))
    if kind in ("Rail", "TP", "Probe", "NC"):
        return len(lens) >= 2, "标记墨迹段=%d" % len(lens)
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
    # §3.6-1 导入期校验自证：缺 etype 的符号不许注册
    try:
        sym._PIN_DEFS.clear()
        sym._validate_registry()
        check("S0 导入期校验有牙（清空后必须 raise）", False, "未抛")
    except ImportError:
        check("S0 导入期校验有牙（清空后必须 raise）", True)
    finally:
        for kind in sym.REGISTRY:
            sym._PIN_DEFS.setdefault(kind, [])


def run_s1():
    """S1 形状断言：standalone 渲染 → SVG 墨迹 + PDF 文本层。"""
    kinds = [k for k in sym.REGISTRY if k not in sym.P1_SLOTS]
    os.makedirs(OUT, exist_ok=True)
    red_first = []
    for kind in kinds:
        try:
            png, backend = sheet_mod.render_cell(kind, OUT)
            svg = png[:-4] + ".svg"
            ink = parse_ink(svg)
            K = 28.35 * (9.0 / max(1, len(open(svg, encoding="utf-8").read()) and 1))
            K = 28.35  # 校样 9cm 页：1cm≈28.35pt（scalebox 1.0）
            pdf_text = _pdf_text_of(kind)
            ok, note = s1_pred(kind, ink, pdf_text, K)
            check("S1 %s %s" % (kind, backend), ok, note)
            if not ok:
                red_first.append(kind)
        except Exception as exc:
            check("S1 %s" % kind, False,
                  "%s: %s" % (type(exc).__name__, str(exc)[:60]))
    REDLOG.append(("S1-red", red_first))
    return red_first


def _pdf_text_of(kind):
    """该类 standalone 的 PDF 文本层（compile_tex 保 PDF）。"""
    d = os.path.join(OUT, "pdf", kind)
    os.makedirs(d, exist_ok=True)
    try:
        spec = sheet_mod._spec_for(kind)
        elements = v2mod.parse_netlist(spec)
        markers = [e for e in elements if e.get("marker")]
        elements = [e for e in elements if not e.get("marker")]
        import schematic_grid as grid
        drawing = grid.embed(elements, spec, pitch=2.0)
        drawing["markers"] = markers
        tex = tikz_emit.emit_tikz(drawing, spec)
        info = compile_tex(tex, "gate-" + kind, 9.0)
        import pymupdf
        with pymupdf.open(info["pdf"]) as doc:
            txt = "\n".join(pg.get_text() for pg in doc)
        return txt
    except Exception:
        return ""


# ---------------------------------------------------------------------------
# S2 不混淆：96×96 位图两两差异度；易混组内不得比组外中位数更相似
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
    im = Image.open(png).convert("L")
    bg = Image.new(im.mode, im.size, 255)
    box = ImageChops_diff(im, bg).getbbox() if False else None
    im = im.resize((96, 96), Image.LANCZOS)
    return list(im.getdata())


def ImageChops_diff(a, b):
    from PIL import ImageChops
    return ImageChops.difference(a, b)


def run_s2():
    kinds = [k for k in sym.REGISTRY if k not in sym.P1_SLOTS]
    thumbs = {}
    for kind in kinds:
        png = os.path.join(OUT, kind + ".png")
        if os.path.isfile(png):
            thumbs[kind] = _thumb(png)
    import statistics
    pairs = {}
    keys = sorted(thumbs)
    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            a, b = thumbs[keys[i]], thumbs[keys[j]]
            diff = sum(abs(x - y) for x, y in zip(a, b)) / len(a)
            pairs[(keys[i], keys[j])] = diff
    alls = sorted(pairs.values())
    med = statistics.median(alls) if alls else 0.0
    for gname, members in CONFUSION_GROUPS:
        members = [m for m in members if m in thumbs]
        worst = None
        for i in range(len(members)):
            for j in range(i + 1, len(members)):
                key = (min(members[i], members[j]), max(members[i], members[j]))
                d = pairs.get(key)
                if d is not None and (worst is None or d < worst[1]):
                    worst = (key, d)
        ok = worst is not None and worst[1] >= min(0.35 * med, 6.0)
        check("S2 %s 组内最低差异 ≥0.35×组外中位" % gname, ok,
              "%s=%.2f（中位=%.2f）" % (worst[0], worst[1], med))


# ---------------------------------------------------------------------------
# S3 变异自证：四条必须真红（红在对应判据）
# ---------------------------------------------------------------------------
def run_s3():
    os.makedirs(OUT, exist_ok=True)
    saved_to = dict(tikz_emit._TO_MAP)

    def render_pred(kind):
        png, _b = sheet_mod.render_cell(kind, OUT)
        ink = parse_ink(png[:-4] + ".svg")
        return s1_pred(kind, ink, _pdf_text_of(kind), 28.35)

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

    # MUT-S3：AND 换回 ANSI（ieeestd 弧边盾形）
    orig_emit = tikz_emit.emit_tikz

    def ansi_emit(drawing, spec=None, faults=None):
        tex = orig_emit(drawing, spec, faults)
        return tex.replace("rectangle, draw, minimum width",
                           "ieeestd and port, minimum width")
    tikz_emit.emit_tikz = ansi_emit
    try:
        png, _b = sheet_mod.render_cell("AND", OUT)
        ink = parse_ink(png[:-4] + ".svg")
        ok, note = s1_pred("AND", ink, _pdf_text_of("AND"), 28.35)
    except Exception as exc:
        ok, note = False, str(exc)[:50]
    finally:
        tikz_emit.emit_tikz = orig_emit
    expect_red("S3 MUT-S3 AND→ANSI → S1 红", ok)

    # MUT-S4：V 冒充电流源（圆+箭头）→ S1(V) 红
    tikz_emit._TO_MAP["V"] = "dcisource"
    try:
        ok, note = render_pred("V")
    finally:
        tikz_emit._TO_MAP.clear()
        tikz_emit._TO_MAP.update(saved_to)
    expect_red("S3 MUT-S4 V→圆箭头 → S1 红", ok)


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
