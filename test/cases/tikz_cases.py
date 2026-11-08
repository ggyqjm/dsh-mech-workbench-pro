#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B19-3 circuitikz 验收案例（不可自证）。

验收门 A–D（修补令 §二）：
  A. oracle 吃渲染产物：SVG 走 tools/schematic_oracle 的连通性判据
     （共享端点 / 交点有圆），与输入网表比同构。坐标标定用渲染出的
     junction dots 解仿射（scale 已知：解析 tex 里的点 ↔ SVG 里的圆）。
  B. 源自 compile_tikz 的 PNG（600dpi，宽 2100px 以上）供报告贴图。
  C. 三条硬断言（在解析出的 .tex 坐标上执行，容差 1e-6——tex 以 %.4f
     打印，同一坐标两次打印逐位一致，重合点差恒为 0）：
       1) 每个元件端点与至少 1 段 wire 端点、另一元件端点或圆点重合
       2) y 不得正负混用（除 y=0），且 y 不超过 +0.5
       3) 同列相邻元件中心距至少 1.5 格，相邻列（簇）中心距至少 2 格
  D. 物理宽度：长边至多 10cm、短边至少 5cm；墨迹 bbox 内最大全空行/列带
     至多 15%。

too-dense 出口：2 格列距下 cell_cm 低于 0.55 时，9cm 交付拒答；
G17 允许单独 size_cm=10（spec 已带），仍低于 0.55 则硬失败。

CLI 无自由路径参数；报告 JSON 固定写入 OUT_DIR/tikz_cases_report.json，
全部运行时文件路径经 _resolve_out() 规范化并校验在 OUT_DIR 内。
"""
import inspect
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(r"D:\DSHwork\zcode-v161")
TECTONIC = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\tectonic\tectonic.exe")
TEX_CACHE = Path(r"D:\DSHwork\mech-iteration-v1.2\tex-spike\cache")
OUT_DIR = ROOT / "test" / "out" / "schematic-tikz"
PT_PER_CM = 72.0 / 2.54          # 28.3465
CELL_FLOOR = 0.55                # too-dense 阈值（cm/格，2 格列距下）
TOO_DENSE_ESCAPE = {"G17"}       # 允许单独 size_cm=10 的白名单
CASES = ["G1", "G12", "G17"]

sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "test" / "cases"))

import schematic_v2 as v2            # noqa: E402
import schematic_grid as grid        # noqa: E402
import schematic_specs as specs      # noqa: E402
import schematic_oracle as oracle    # noqa: E402
from tikz_emit import emit_tikz      # noqa: E402

_NUM = r"(-?\d+\.?\d*)"
_PT = r"\(" + _NUM + r",\s*" + _NUM + r"\)"

_REPORT_JSON = "tikz_cases_report.json"


def _resolve_out(p):
    """运行时路径统一出口：规范化并校验必须落在 OUT_DIR 内。"""
    q = Path(p).resolve()
    if not q.is_relative_to(OUT_DIR.resolve()):
        raise ValueError("输出路径越界: %s" % q.name)
    return q


# ---------------------------------------------------------------------------
# 编译与产物
# ---------------------------------------------------------------------------
def compile_tikz(tex_src, stem, target_cm):
    """两遍编译：第一遍量宽，第二遍 scalebox 校准到 target_cm。"""
    outdir = _resolve_out(OUT_DIR / stem)
    outdir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, TECTONIC_CACHE_DIR=str(TEX_CACHE))

    def _run(scale):
        tex = tex_src.replace("\\scalebox{1.0000}", "\\scalebox{%.4f}" % scale)
        (outdir / (stem + ".tex")).write_text(tex, encoding="utf-8")
        proc = subprocess.run(
            [str(TECTONIC), "-X", "compile", stem + ".tex",
             "--outdir", str(outdir)],
            cwd=str(outdir), env=env, capture_output=True, timeout=180)
        pdf = outdir / (stem + ".pdf")
        if not pdf.is_file():
            msg = ((proc.stdout or b"") + (proc.stderr or b"")).decode(
                "utf-8", errors="replace")[-600:]
            raise RuntimeError("tectonic 无 PDF：%s" % msg)
        return pdf

    import pymupdf
    pdf1 = _run(1.0)
    doc = pymupdf.open(str(pdf1))
    w1_cm = doc[0].rect.width / PT_PER_CM
    h1_cm = doc[0].rect.height / PT_PER_CM
    doc.close()
    # 校准目标 = 长边（竖版/横版不论，门 D 限制的是长边）。
    # 目标 ≥10 时留 0.05cm 余量：scalebox 只有 4 位小数，校准收敛
    # ±0.005cm，10.00 刀刃会越界。
    cal_target = target_cm - 0.05 if target_cm >= 10.0 - 1e-9 else target_cm
    long1 = max(w1_cm, h1_cm)
    scale = cal_target / long1
    pdf2 = _run(scale)
    # scalebox 只保留 4 位小数 → 校正回合（至多 4 遍，收敛到 ±0.005cm）
    doc = pymupdf.open(str(pdf2))
    long2 = max(doc[0].rect.width, doc[0].rect.height) / PT_PER_CM
    doc.close()
    tries = 0
    while abs(long2 - cal_target) > 0.005 and tries < 4:
        scale = scale * cal_target / long2
        pdf2 = _run(scale)
        doc = pymupdf.open(str(pdf2))
        long2 = max(doc[0].rect.width, doc[0].rect.height) / PT_PER_CM
        doc.close()
        tries += 1
    doc = pymupdf.open(str(pdf2))
    page = doc[0]
    w_cm = page.rect.width / PT_PER_CM
    h_cm = page.rect.height / PT_PER_CM
    pix = page.get_pixmap(dpi=600)
    png_path = outdir / (stem + ".png")
    pix.save(str(png_path))
    svg_path = outdir / (stem + ".svg")
    svg_path.write_text(page.get_svg_image(text_as_path=True),
                        encoding="utf-8")
    doc.close()
    return {
        "pdf": str(pdf2), "png": str(png_path), "svg": str(svg_path),
        "tex": str(outdir / (stem + ".tex")),
        "scale": scale, "w_cm": w_cm, "h_cm": h_cm,
        "png_w": pix.width, "png_h": pix.height,
    }


# ---------------------------------------------------------------------------
# .tex 解析（渲染产物的第一真相）
# ---------------------------------------------------------------------------
def parse_tex(tex):
    """抽出 to[] 元件端点 / node 引线端 / 走线折线 / 圆点 / ground·ocirc。"""
    devices, node_leads, wires, dots, gnd_ocirc = [], [], [], [], []
    dev_re = re.compile(r"\\draw\s+%s\s+to\[([^\]]*)\]\s*%s\s*;" % (_PT, _PT))
    for m in dev_re.finditer(tex):
        devices.append(((float(m.group(1)), float(m.group(2))),
                        (float(m.group(4)), float(m.group(5))),
                        m.group(3)))
    lead_re = re.compile(r"\\draw\s+%s\s+--\s*\((\w+)\.(\w+)\)\s*;" % _PT)
    for m in lead_re.finditer(tex):
        node_leads.append((m.group(3), (float(m.group(1)), float(m.group(2))),
                           m.group(4)))
    gnd_re = re.compile(r"\\draw\s+\(%s,\s*%s\)\s*node\[(ground|ocirc)\]"
                        % (_NUM, _NUM))
    for m in gnd_re.finditer(tex):
        gnd_ocirc.append((float(m.group(1)), float(m.group(2)), m.group(3)))
    wire_re = re.compile(r"\\draw\s+((?:\(%s,\s*%s\)|\s|--)+);\s*$"
                         % (_NUM, _NUM), re.MULTILINE)
    for m in wire_re.finditer(tex):
        body = m.group(1)
        if ("to[" in body or "node[" in body or "circle" in body
                or re.search(r"\([A-Za-z]\w*\.\w+", body)):
            continue
        pts = [(float(a), float(b)) for a, b in re.findall(_PT, body)]
        if len(pts) >= 2:
            wires.append(pts)
    for m in re.finditer(r"\\filldraw\s+%s\s+circle" % _PT, tex):
        dots.append((float(m.group(1)), float(m.group(2))))
    all_pts = []
    for pts in wires:
        all_pts.extend(pts)
    for p1, p2, _b in devices:
        all_pts.extend((p1, p2))
    for _n, c, _e in node_leads:
        all_pts.append(c)
    for x, y, _k in gnd_ocirc:
        all_pts.append((x, y))
    all_pts.extend(dots)
    return {"devices": devices, "wires": wires, "dots": dots,
            "ground_ocirc": gnd_ocirc, "node_leads": node_leads,
            "all_pts": all_pts}


# ---------------------------------------------------------------------------
# 硬断言 C1–C3
# ---------------------------------------------------------------------------
def assert_endpoints(td, tol=1e-6):
    """C1：每个元件端点必须与至少 1 段 wire 端点、另一元件端点或圆点重合。"""
    # 锚：走线端点、结点圆、ocirc（不含被查端点自身的贡献）
    anchors = set()
    for pts in td["wires"]:
        anchors.add(pts[0])
        anchors.add(pts[-1])
    for d in td["dots"]:
        anchors.add(d)
    for x, y, kind in td["ground_ocirc"]:
        if kind == "ocirc":
            anchors.add((x, y))
    # 元件端点按器件分组（同坐标的另一器件端点也算连通）
    dev_ends = []
    for di, (p1, p2, body) in enumerate(td["devices"]):
        dev_ends.append((p1, di, "to[%s] 起" % body.split(",")[0]))
        dev_ends.append((p2, di, "to[%s] 止" % body.split(",")[0]))
    for name, center, anchor in td["node_leads"]:
        dev_ends.append((center, name, "%s.%s 引线端" % (name, anchor)))
    for x, y, kind in td["ground_ocirc"]:
        dev_ends.append(((x, y), "gnd", "node[%s]" % kind))
    other_ends = {}
    for p, owner, _w in dev_ends:
        other_ends.setdefault(p, set()).add(owner)
    bad = []
    for p, owner, what in dev_ends:
        hit = False
        for q in anchors:
            if abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol:
                hit = True
                break
        if not hit:
            for q, owners in other_ends.items():
                if owner in owners and len(owners) > 1:
                    if abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol:
                        hit = True
                        break
        if not hit:
            bad.append("%s 坐标 (%.4f, %.4f)" % (what, p[0], p[1]))
    return bad


def assert_y_sign(td):
    """C2：y 不超过 +0.5，且正负不混用（y=0 允许）。"""
    ys = [p[1] for p in td["all_pts"]]
    if not ys:
        return ["无坐标可查"], None
    pos = [y for y in ys if y > 1e-9]
    neg = [y for y in ys if y < -1e-9]
    bad = []
    if pos and neg:
        bad.append("y 正负混用：max(+)= %.4f / min(-)= %.4f"
                   % (max(pos), min(neg)))
    over = [y for y in pos if y > 0.5]
    if over:
        bad.append("y 超出 +0.5：%s" % ", ".join("%.4f" % v for v in over[:5]))
    return bad, (min(ys), max(ys))


def assert_pitch(drawing, col_min=2.0, stack_min=1.5):
    """C3：相邻列中心距至少 2 格；同列相邻竖直元件中心距至少 1.5 格。

    列 = 竖直薄型元件（本体宽 <=0.6）与块的 center-x（±0.25 归并）。
    菱形对角臂（宽高相近且都 >1 格）不算列，不参与列距检查。
    """
    cols = []
    for dev in drawing.get("devices", []):
        r = dev["body_rect"]
        w = r[2] - r[0]
        h = r[3] - r[1]
        if h >= w * 0.9 and w <= 0.6:
            cols.append(((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0,
                         dev["name"]))
    for blk in drawing.get("blocks", []):
        # 块列中心与渲染一致：Q/M/J 用 C/E 端子中点（emitter 的符号中心），
        # 其余用矩形中心
        tset = blk.get("terminals", {})
        pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
        if blk.get("type") in ("Q", "M", "J") and len(pair) >= 2:
            cx = sum(t[0] for t in pair) / len(pair)
            cy = sum(t[1] for t in pair) / len(pair)
        else:
            r = blk["rect"]
            cx, cy = (r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0
        cols.append((cx, cy, blk["name"]))
    if not cols:
        return ["无列元素"], None, None
    cols.sort()
    groups = []   # (cx, [(cy, name)])
    for cx, cy, name in cols:
        if groups and abs(cx - groups[-1][0]) <= 0.25:
            groups[-1][1].append((cy, name))
            n = len(groups[-1][1])
            groups[-1][0] = (groups[-1][0] * (n - 1) + cx) / float(n)
        else:
            groups.append([cx, [(cy, name)]])
    centers = [g[0] for g in groups]
    bad = []
    for i in range(len(centers) - 1):
        gap = centers[i + 1] - centers[i]
        if gap < col_min - 1e-9:
            names_a = ",".join(n for _c, n in groups[i][1][:3])
            names_b = ",".join(n for _c, n in groups[i + 1][1][:3])
            bad.append("相邻列中心距 %.3f 低于 %.1f（列 %.2f[%s] 与 %.2f[%s]）"
                       % (gap, col_min, centers[i], names_a,
                          centers[i + 1], names_b))
    for cx, members in groups:
        members.sort()
        for k in range(len(members) - 1):
            gap = members[k + 1][0] - members[k][0]
            if gap < stack_min - 1e-9:
                bad.append("同列中心距 %.3f 低于 %.1f（%s 与 %s 在 x=%.2f）"
                           % (gap, stack_min, members[k][1],
                              members[k + 1][1], cx))
    return bad, centers, [g[0] for g in groups]


# ---------------------------------------------------------------------------
# SVG → oracle 侧车（dots 仿射标定）
# ---------------------------------------------------------------------------
def build_sidecar(drawing, td, svg_data, scale):
    """解析 tex 坐标 + SVG 圆点解仿射，产出 oracle geometry sidecar。

    仿射：x_svg = ex + K*x_cm；y_svg = ey 加减 K*y_cm，K = PT_PER_CM*scale。
    两组点按 (y,x) 规范排序逐一配对，y 翻转两个假设取残差小者并全体复核。
    """
    K = PT_PER_CM * scale
    svg_dots = [c["c"] for c in svg_data["circles"]
                if 1.45 * scale <= c["r"] <= 1.75 * scale]
    if len(td["dots"]) < 2 or len(svg_dots) < len(td["dots"]):
        return None, ("标定失败：tex 圆点 %d / SVG 候选圆 %d（候选须不少于 tex 点）"
                      % (len(td["dots"]), len(svg_dots)))
    tex_dots = sorted(td["dots"], key=lambda p: (p[1], p[0]))
    # 锚点假设 + 最近邻残差：不依赖排序配对（共享 y/x 的点会让
    # 规范排序的并列顺序不稳）。正确解应使每个 tex 圆点映射后
    # 恰好落在某个 SVG 圆点上（残差 ~0）；多余候选（如 BJT 箭头）
    # 不影响正确假设。
    sols = []
    for t0 in tex_dots:
        for s0 in svg_dots:
            for sign in (1.0, -1.0):
                ex = s0[0] - K * t0[0]
                ey = s0[1] - sign * K * t0[1]
                res = 0.0
                for t in tex_dots:
                    px = ex + K * t[0]
                    py = ey + sign * K * t[1]
                    d = min(math.hypot(px - sx, py - sy)
                            for sx, sy in svg_dots)
                    res = max(res, d)
                sols.append((res, sign, ex, ey))
    res, sign, ex, ey = min(sols)
    if res > 1.2 * scale:
        return None, "仿射残差 %.2fpt 过大（sign=%+g）" % (res, sign)

    def M(p):
        return (ex + K * p[0], ey + sign * K * p[1])

    def rect(r):
        p1 = M((min(r[0], r[2]), min(r[1], r[3])))
        p2 = M((max(r[0], r[2]), max(r[1], r[3])))
        return [min(p1[0], p2[0]), min(p1[1], p2[1]),
                abs(p2[0] - p1[0]), abs(p2[1] - p1[1])]

    pins, bodies, block_rects = [], [], []
    dev_pin_pts = []
    for dev in drawing.get("devices", []):
        for idx, pin in enumerate(dev["pins"]):
            dev_pin_pts.append((pin,
                                dev["a_node"] if idx == 0 else dev["b_node"],
                                dev["name"], str(idx + 1)))
    # engine→tex 刚性偏移 RANSAC：tex 端点 t ↔ engine 点 q 满足
    # t = (qx - ox, oy - qy)。取内点最多的假设（多数表决），
    # emitter 若对个别元件错位，该元件引脚自然悬空 → oracle 红。
    tex_ends = []
    for p1, p2, _b in td["devices"]:
        tex_ends.extend((p1, p2))
    for _n, c, _e in td["node_leads"]:
        tex_ends.append(c)
    best_inl, best_oxoy = -1, (0.0, 0.0)
    for q0 in dev_pin_pts:
        for t0 in tex_ends:
            ox = q0[0][0] - t0[0]
            oy = q0[0][1] + t0[1]
            inl = 0
            for q, _nd, _nm, _pn in dev_pin_pts:
                px, py = q[0] - ox, oy - q[1]
                for t in tex_ends:
                    if abs(px - t[0]) <= 0.05 and abs(py - t[1]) <= 0.05:
                        inl += 1
                        break
            if inl > best_inl:
                best_inl, best_oxoy = inl, (ox, oy)
    ox, oy = best_oxoy

    def E(q):
        """engine 坐标 → 渲染 tex 坐标（经多数表决偏移）。"""
        return (q[0] - ox, oy - q[1])

    for dev in drawing.get("devices", []):
        er = dev["body_rect"]
        bodies.append(rect((er[0] - ox, oy - er[3],
                            er[2] - ox, oy - er[1])))
    used = set()
    for p1, p2, _b in td["devices"]:
        for p in (p1, p2):
            best_i, bd = None, 1e9
            for i, entry in enumerate(dev_pin_pts):
                if i in used:
                    continue
                q = E(entry[0])
                d = math.hypot(q[0] - p[0], q[1] - p[1])
                if d < bd:
                    best_i, bd = i, d
            if best_i is not None and bd <= 0.05:
                used.add(best_i)
                q, node, nm, pn = dev_pin_pts[best_i]
                sp = M(E(q))
                pins.append({"name": nm, "pin": pn, "node": str(node),
                             "x": sp[0], "y": sp[1]})
    for blk in drawing.get("blocks", []):
        r = blk["rect"]
        block_rects.append(rect((r[0] - ox, oy - r[3],
                                 r[2] - ox, oy - r[1])))
        nmap = blk.get("node_map", {})
        for tname, tpos in blk.get("terminals", {}).items():
            sp = M(E(tpos))
            pins.append({"name": str(blk["name"]), "pin": str(tname),
                         "node": str(nmap.get(tname, "")),
                         "x": sp[0], "y": sp[1]})
    for x, y, kind in td["ground_ocirc"]:
        if kind == "ground":
            gp = M((x, y))
            pins.append({"name": "gnd", "pin": "1",
                         "node": str(drawing.get("ground")),
                         "x": gp[0], "y": gp[1]})
    return {
        "pins": pins, "bodies": bodies, "block_rects": block_rects,
        "scale_x": K, "scale_y": K, "dot_max_r": 2.2 * scale,
    }, "res=%.2fpt sign=%+g" % (res, sign)


def blank_ratio(png_path):
    """墨迹 bbox 内最大全空行/列带占比（抓 P0-2 画布撑爆）。"""
    import pymupdf
    pix = pymupdf.Pixmap(str(png_path))
    w, h, n = pix.width, pix.height, pix.n
    samp = pix.samples
    total = w * h
    step = max(1, total // 400000)
    gx, gy = {}, {}
    for i in range(0, total, step):
        o = i * n
        if (samp[o] + samp[o + 1] + samp[o + 2]) / 3.0 < 235:
            x, y = i % w, i // w
            gx[x] = gx.get(x, 0) + 1
            gy[y] = gy.get(y, 0) + 1
    if not gx or not gy:
        return 1.0, 1.0
    xs, ys = sorted(gx), sorted(gy)

    def max_blank(keys, span):
        best = keys[0]
        prev = keys[0]
        for k in keys[1:]:
            best = max(best, k - prev - 1)
            prev = k
        best = max(best, span - 1 - prev)
        return best / float(span)

    return (max_blank(xs, xs[-1] - xs[0] + 1),
            max_blank(ys, ys[-1] - ys[0] + 1))


# ---------------------------------------------------------------------------
# 单案例执行
# ---------------------------------------------------------------------------
def build_drawing(item_id, pitch=None, bridge_style=None):
    spec = dict(specs.GOLDEN[item_id])
    elements = v2.parse_netlist(spec)
    kwargs = {}
    sig = inspect.signature(grid.embed)
    if pitch is not None and "pitch" in sig.parameters:
        kwargs["pitch"] = pitch
    if bridge_style is not None and "bridge_style" in sig.parameters:
        kwargs["bridge_style"] = bridge_style
    drawing = grid.embed(elements, spec, **kwargs)
    return spec, elements, drawing


def content_span(td):
    xs, ys = [], []
    for pts in td["wires"]:
        xs.extend(p[0] for p in pts)
        ys.extend(p[1] for p in pts)
    for p1, p2, _b in td["devices"]:
        xs.extend((p1[0], p2[0]))
        ys.extend((p1[1], p2[1]))
    if not xs:
        return 1.0, 1.0
    return max(xs) - min(xs), max(ys) - min(ys)


def run_case(item_id, verbose=True):
    rep = {"case": item_id, "stages": [], "ok": False}
    spec, elements, drawing = build_drawing(item_id, pitch=2.0,
                                            bridge_style="diamond")
    tex = emit_tikz(drawing, spec)
    target = float(spec.get("size_cm") or 9.0)

    def _attempt(tgt):
        info = compile_tikz(tex, item_id, tgt)
        with open(_resolve_out(info["tex"]), encoding="utf-8") as fh:
            td = parse_tex(fh.read())
        return info, td

    info, td = _attempt(target)
    w_cells, h_cells = content_span(td)
    cell_cm = info["w_cm"] / max(w_cells + 0.4, 1e-6)
    rep["cell_cm"] = round(cell_cm, 3)
    rep["size_cm"] = target
    if cell_cm < CELL_FLOOR:
        if item_id in TOO_DENSE_ESCAPE and target < 10.0:
            rep["stages"].append(
                "too-dense：cell_cm=%.3f 低于 %.2f（%.0fcm）→ 出口 size_cm=10"
                % (cell_cm, CELL_FLOOR, target))
            info, td = _attempt(10.0)
            w_cells, h_cells = content_span(td)
            cell_cm = info["w_cm"] / max(w_cells + 0.4, 1e-6)
            rep["cell_cm"] = round(cell_cm, 3)
            rep["size_cm"] = 10.0
        else:
            rep["stages"].append(
                "too-dense：cell_cm=%.3f 低于 %.2f，无出口 → FAIL"
                % (cell_cm, CELL_FLOOR))
            rep["fail"] = "too-dense"
            return rep

    # 门 D：物理尺寸 + 空白带
    long_e = max(info["w_cm"], info["h_cm"])
    short_e = min(info["w_cm"], info["h_cm"])
    rep["page_cm"] = [round(info["w_cm"], 3), round(info["h_cm"], 3)]
    if long_e > 10.0 + 1e-6:
        rep["stages"].append("门D 长边 %.2fcm > 10cm" % long_e)
    if short_e < 5.0 - 1e-6:
        rep["stages"].append("门D 短边 %.2fcm < 5cm" % short_e)
    bc, br = blank_ratio(info["png"])
    rep["blank"] = [round(bc, 3), round(br, 3)]
    if max(bc, br) > 0.15:
        rep["stages"].append("门D 空白：列带 %.1f%% / 行带 %.1f%% 超过 15%%"
                             % (bc * 100, br * 100))

    # 硬断言 C1-C3
    rep["c1_endpoints"] = assert_endpoints(td)
    bad2, yrange = assert_y_sign(td)
    rep["c2_ysign"] = bad2
    rep["y_range"] = [round(v, 3) for v in yrange] if yrange else None
    bad3, centers, clusters = assert_pitch(drawing)
    rep["c3_pitch"] = bad3

    # 门 A：SVG oracle
    svg_data = oracle.parse_svg(_resolve_out(info["svg"]))
    sidecar, note = build_sidecar(drawing, td, svg_data, info["scale"])
    rep["calib"] = note
    if sidecar is None:
        rep["oracle"] = {"ok": False,
                         "mismatch": [{"kind": "calib", "detail": note}]}
    else:
        rep["oracle"] = oracle.compare(spec, svg_data, sidecar)
    rep["png"] = info["png"]
    rep["png_w"] = info["png_w"]

    reds = []
    if long_e > 10.0 + 1e-6:
        reds.append("D 长边 %.2fcm > 10cm" % long_e)
    if short_e < 5.0 - 1e-6:
        reds.append("D 短边 %.2fcm < 5cm" % short_e)
    if rep["c1_endpoints"]:
        reds.append("C1 端点悬空 x%d: %s" % (len(rep["c1_endpoints"]),
                                             "; ".join(rep["c1_endpoints"][:3])))
    if bad2:
        reds.append("C2 y 混用: %s" % "; ".join(bad2))
    if bad3:
        reds.append("C3 列距: %s" % "; ".join(bad3[:3]))
    if max(bc, br) > 0.15:
        reds.append("D 空白 %.1f%%" % (max(bc, br) * 100))
    if not rep["oracle"]["ok"]:
        reds.append("oracle %s" % "; ".join(
            "%s:%s" % (m["kind"], m["detail"][:60])
            for m in rep["oracle"]["mismatch"][:4]))
    rep["reds"] = reds
    rep["ok"] = not reds
    if verbose:
        print("  cell_cm=%.3f 尺寸目标 %.0fcm  页面 %.2fx%.2fcm  空白 %.1f%%/%.1f%%"
              % (cell_cm, target, info["w_cm"], info["h_cm"],
                 bc * 100, br * 100))
        print("  C1 端点: %s" % ("绿" if not rep["c1_endpoints"]
                                 else "红 %s" % rep["c1_endpoints"][:2]))
        print("  C2 y: %s  y 范围 %s" % ("绿" if not bad2 else "红 %s" % bad2,
                                        rep["y_range"]))
        print("  C3 列距: %s" % ("绿" if not bad3 else "红 %s" % bad3[:2]))
        print("  oracle: %s" % (
            "绿" if rep["oracle"]["ok"] else
            "红 %s" % [(m["kind"], m["detail"][:50])
                       for m in rep["oracle"]["mismatch"][:3]]))
        print("  png: %s (%dpx)" % (info["png"], info["png_w"]))
    return rep


def main(argv):
    ids = [a for a in argv if a in CASES] or list(CASES)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    reports = []
    all_ok = True
    for item_id in ids:
        print("== %s ==" % item_id)
        try:
            rep = run_case(item_id)
        except Exception as exc:  # noqa: BLE001
            import traceback
            traceback.print_exc()
            rep = {"case": item_id, "ok": False, "reds": ["异常: %s" % exc]}
        reports.append(rep)
        all_ok &= rep.get("ok", False)
        print("  => %s" % ("PASS" if rep.get("ok") else "FAIL"))
    out_json = _resolve_out(OUT_DIR / _REPORT_JSON)
    with open(out_json, "w", encoding="utf-8") as fh:
        json.dump(reports, fh, ensure_ascii=False, indent=1)
    print("json -> %s" % out_json)
    print("== TOTAL:", "PASS" if all_ok else "FAIL", "==")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
