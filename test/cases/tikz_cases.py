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

ROOT = Path(__file__).resolve().parents[2]   # B20：worktree 兼容（原硬编码主树路径）
# Z1.5：引擎/缓存路径支持 $MECH_TECTONIC / $MECH_TEX_CACHE 覆盖（默认保持原路径）。
# 只是发现路径的机器适配，判据/阈值/容差一字未动。
TECTONIC = Path(os.environ.get("MECH_TECTONIC")
                or ROOT / "tools" / "bin" / "tectonic" / "tectonic.exe")
TEX_CACHE = Path(os.environ.get("MECH_TEX_CACHE")
                 or ROOT / "tools" / "tex-cache")
OUT_DIR = ROOT / "test" / "out" / "schematic-tikz"
PT_PER_CM = 72.0 / 2.54          # 28.3465
CELL_FLOOR = 0.55                # too-dense 阈值（cm/格，2 格列距下）
TOO_DENSE_ESCAPE = {"G17"}       # 允许单独 size_cm=10 的白名单
# B21-5：从 3 张扩到 9 张，必含 G22/G25（IC 类）与 L2/L5（块类）。
CASES = ["G1", "G12", "G14", "G17", "G22", "G25", "L2", "L5", "F1"]

sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "test" / "cases"))

import schematic_v2 as v2            # noqa: E402
import schematic_grid as grid        # noqa: E402
import schematic_specs as specs      # noqa: E402
import schematic_oracle as oracle    # noqa: E402
from tikz_emit import emit_tikz            # noqa: E402
import schematic_labels as labels_layer    # noqa: E402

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
def compile_tikz(tex_src, stem, target_cm, final=True):
    """编译：pass-1（scale 1，量宽 + 标签实测）→（final 时）校准 pass-2。

    返回含 pass1_text_svg（scale=1 的 text 模式 SVG，供 pass-A 实盒匹配）。
    """
    outdir = _resolve_out(OUT_DIR / stem)
    outdir.mkdir(parents=True, exist_ok=True)
    # v1.7.1：TEMP/TMP 固定到 repo 下 tex-cache/tmp——AppData\Local\Temp 在部分
    # 机器被安全策略拦截（os error 5），tectonic 写临时文件失败导致"无 PDF"且
    # msg 为空（schematic_real_problems 偶发红的根因；产品链 _run_engine 同修）。
    _REPO_TMP = str(TEX_CACHE.parent / "tmp")
    os.makedirs(_REPO_TMP, exist_ok=True)
    env = dict(os.environ, TECTONIC_CACHE_DIR=str(TEX_CACHE),
               TEMP=_REPO_TMP, TMP=_REPO_TMP)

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
    p1 = doc[0]
    w1_cm = p1.rect.width / PT_PER_CM
    h1_cm = p1.rect.height / PT_PER_CM
    pass1_text_svg = outdir / (stem + ".pass1.text.svg")
    pass1_text_svg.write_text(p1.get_svg_image(text_as_path=False),
                              encoding="utf-8")
    doc.close()
    if not final:
        return {
            "pdf": str(pdf1), "pass1_text_svg": str(pass1_text_svg),
            "scale": 1.0, "w_cm": w1_cm, "h_cm": h1_cm,
        }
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
    text_svg_path = outdir / (stem + ".text.svg")
    text_svg_path.write_text(page.get_svg_image(text_as_path=False),
                             encoding="utf-8")
    doc.close()
    return {
        "pdf": str(pdf2), "png": str(png_path), "svg": str(svg_path),
        "text_svg": str(text_svg_path),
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
# 门 E：三条标注 lint（解析最终 text-SVG 的文本节点，B19-4 §3C）
# ---------------------------------------------------------------------------
def _first_num(raw, default=0.0):
    """SVG 属性可能是空格分隔的数字列表，取首个。"""
    if raw is None:
        return default
    parts = str(raw).replace(",", " ").split()
    if not parts:
        return default
    try:
        return float(parts[0])
    except ValueError:
        return default


def _num_list(raw):
    """SVG 属性可能是空格分隔的数字列表，全部转 float（非法项跳过）。"""
    if raw is None:
        return []
    out = []
    for tok in str(raw).replace(",", " ").split():
        try:
            out.append(float(tok))
        except ValueError:
            pass
    return out


def extract_text_labels(text_svg_path):
    """从 text 模式 SVG 提取标签（B20 重写：节点级分组 + 邻近合并）。

    旧实现按 transform 属性字符串分组——不同物理位置的 <text> 节点共享
    同一 transform（含空串）时，字形会并进一个跨距巨大的"幽灵组"，产生
    幽灵盒与假相交；上下标等字体切换产生的碎片也会各成一组导致 E2 漏字。
    新实现：**每个 <text> 节点 = 一个记录**（自带矩阵/字号/字形），
    再把"同角度、基线带重叠、x 间隙 ≤5pt"的相邻碎片合并为一个标签
    （下标 21 与主体 R 就是这样合回来的）。这是修提取精度（消假阳性
    与假阴性），不放宽任何判据。

    返回 [{"box":[x0,y0,x1,y1], "angle":deg, "text":str, "pt":[x,y]}...]。
    """
    import xml.etree.ElementTree as ET
    from schematic_oracle import _parse_transform, _apply  # noqa: E402

    root = ET.parse(str(text_svg_path)).getroot()
    records = []

    def walk(node, matrix):
        tag = node.tag.split("}")[-1]
        local = _parse_transform(node.get("transform"))
        a1, b1, c1, d1, e1, f1 = matrix
        a2, b2, c2, d2, e2, f2 = local
        combined = (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                    a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                    a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)
        if tag == "text":
            fs_attr = None
            for k, v in node.attrib.items():
                if k.endswith("font-size"):
                    try:
                        fs_attr = float(v)
                    except ValueError:
                        pass
            fs = fs_attr or 10.0
            glyphs = []
            for tspan in node:
                if tspan.tag.split("}")[-1] != "tspan":
                    continue
                # B21-5 修补：tspan 的 x/y 是空格分隔的**逐字形**坐标列表
                # （如 x="-52.37 -47.39 -42.41 -37.43" 对应 "7805"）。
                # 旧实现只取首值，导致标签盒宽度只剩 1 个字符宽——"IN" 盒
                # 仅 2px、压字/叠字全抓不到（G22 假绿根源）。
                # 现按字符一一配对；数量不符时退回首值（老行为）。
                xs = _num_list(tspan.get("x"))
                ys = _num_list(tspan.get("y"))
                ch = (tspan.text or "")
                if ch and len(xs) == len(ch):
                    yy = ys[0] if ys else 0.0
                    for k, c in enumerate(ch):
                        glyphs.append((xs[k], ys[k] if k < len(ys) else yy, c))
                elif ch:
                    tx = xs[0] if xs else 0.0
                    ty = ys[0] if ys else 0.0
                    glyphs.append((tx, ty, ch))
            if glyphs:
                records.append({"matrix": combined, "fs": fs,
                                "glyphs": glyphs})
        for child in list(node):
            walk(child, combined)

    walk(root, (1, 0, 0, 1, 0, 0))

    # ---- 碎片合并：同角度、y 带重叠、x 间隙 ≤5pt 的相邻记录 ----
    for rec in records:
        rec["_ang"] = round(math.degrees(
            math.atan2(rec["matrix"][1], rec["matrix"][0])), 1)
        pts = [_apply(rec["matrix"], x, y) for x, y, _ch in rec["glyphs"]]
        rec["_pts"] = pts
        rec["_y"] = min(p[1] for p in pts)
        rec["_x0"] = min(p[0] for p in pts)
        rec["_x1"] = max(p[0] for p in pts)
    records.sort(key=lambda r: (r["_y"], r["_x0"]))
    merged = []
    used = [False] * len(records)
    for i, rec in enumerate(records):
        if used[i]:
            continue
        group = [rec]
        used[i] = True
        changed = True
        while changed:
            changed = False
            for j, other in enumerate(records):
                if used[j]:
                    continue
                head = group[-1]
                if abs(other["_ang"] - rec["_ang"]) > 1.0:
                    continue
                if abs(other["_y"] - rec["_y"]) > 6.0:
                    continue
                gap = max(head["_x0"], other["_x0"]) - \
                    min(head["_x1"], other["_x1"])
                if gap > 5.0:
                    continue
                group.append(other)
                used[j] = True
                changed = True
        glyphs = []
        for g in group:
            glyphs.extend(g["glyphs"])
        a, b, c, d, e, f = group[0]["matrix"]
        ang = math.degrees(math.atan2(b, a))
        fs = max(g_["fs"] for g_ in group)
        pts = [_apply(g["matrix"], x, y) for g in group
               for x, y, _ch in g["glyphs"]]
        text = "".join(ch for _x, _y, ch in
                       sorted(glyphs, key=lambda t: (t[0], t[1])))
        # B21-5 修补：按**行**（原始 <text>）算墨迹盒再取并集，而不是用
        # 整条标签的最大字号一刀切。旧口径右缘 +0.36fs 会把 R₁₁ 的下标
        # 右缘多算 1.3px，把旁边 3.3kΩ 判成叠字（G17 假阳性）。行元数据
        # runs 同时供"同基线 + x 交叠"的叠字检测使用（G22 的 IN/7805/OUT
        # 三个独立文本被合并成一条，仅靠合并盒无法识别）。
        runs = []
        for g in group:
            gx = [p[0] for p in g["_pts"]]
            gy = [p[1] for p in g["_pts"]]
            if not gx:
                continue
            # x1 补一个字宽——单字形行（如 C₂ 的 "C"）否则宽度为 0，与压上
            # 来的邻行无法判交叠。多字形行用相邻字形间距的中位数（真实字宽，
            # 10pt≈3.65px），单字形行退 0.25fs（标点字宽偏小，0.36fs 会误报）。
            gs = sorted(gx)
            if len(gs) >= 2:
                deltas = [b - a for a, b in zip(gs, gs[1:]) if b - a > 0.1]
                adv = sorted(deltas)[len(deltas) // 2] if deltas else 0.25 * g["fs"]
            else:
                adv = 0.25 * g["fs"]
            runs.append({"fs": g["fs"], "x0": min(gx),
                         "x1": max(gx) + adv,
                         "y": min(gy), "text": "".join(
                             ch for _x, _y, ch in
                             sorted(g["glyphs"], key=lambda t: (t[0], t[1])))})
        if runs:
            box = [min(r["x0"] - 0.06 * r["fs"] for r in runs),
                   min(r["y"] - 0.72 * r["fs"] for r in runs),
                   max(r["x1"] for r in runs),
                   max(r["y"] + 0.22 * r["fs"] for r in runs)]
        else:
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            box = [min(xs) - 0.06 * fs, min(ys) - 0.72 * fs,
                   max(xs) + 0.36 * fs, max(ys) + 0.22 * fs]
        labels_rec = {"box": box, "angle": ang, "text": text,
                      "pt": pts[0], "fs": fs, "runs": runs}
        merged.append(labels_rec)
    return merged


def extract_glyph_records(text_svg_path):
    """SVG → 字形记录（B20：节点级，每 <text> 节点一条，不合并）。

    返回 [{"matrix", "fs", "glyphs":[(x,y,ch)], "angle":deg,
           "text":str, "pt":(x,y)}...]——角度/文本/位置供门 E 的旋转
    检查与行流存在性检查使用。
    """
    import xml.etree.ElementTree as ET
    from schematic_oracle import _parse_transform, _apply  # noqa: E402

    root = ET.parse(str(text_svg_path)).getroot()
    records = []

    def walk(node, matrix):
        tag = node.tag.split("}")[-1]
        local = _parse_transform(node.get("transform"))
        a1, b1, c1, d1, e1, f1 = matrix
        a2, b2, c2, d2, e2, f2 = local
        combined = (a1 * a2 + c1 * b2, b1 * a2 + d1 * b2,
                    a1 * c2 + c1 * d2, b1 * c2 + d1 * d2,
                    a1 * e2 + c1 * f2 + e1, b1 * e2 + d1 * f2 + f1)
        if tag == "text":
            fs_attr = None
            for k, v in node.attrib.items():
                if k.endswith("font-size"):
                    try:
                        fs_attr = float(v)
                    except ValueError:
                        pass
            fs = fs_attr or 10.0
            glyphs = []
            for tspan in node:
                if tspan.tag.split("}")[-1] != "tspan":
                    continue
                tx = _first_num(tspan.get("x"), 0.0)
                ty = _first_num(tspan.get("y"), 0.0)
                ch = (tspan.text or "")
                if ch:
                    glyphs.append((tx, ty, ch))
            if glyphs:
                pts = [_apply(combined, x, y) for x, y, _ch in glyphs]
                text = "".join(ch for _x, _y, ch in
                               sorted(glyphs, key=lambda t: (t[0], t[1])))
                ang = math.degrees(math.atan2(combined[1], combined[0]))
                records.append({"matrix": combined, "fs": fs,
                                "glyphs": glyphs, "angle": ang,
                                "text": text, "pt": pts[0],
                                "_y": min(p[1] for p in pts),
                                "_x0": min(p[0] for p in pts),
                                "_x1": max(p[0] for p in pts)})
        for child in list(node):
            walk(child, combined)

    walk(root, (1, 0, 0, 1, 0, 0))
    return records


def _band_stream(records, band_tol=2.0):
    """字形记录 → "渲染串"集合（存在性检查用，抗碎片化）。

    链式基线带聚类（与上一条记录比 y）后，每个带内按 x 排序，取所有
    **连续 1~4 条记录**的文本拼接作为候选串——一个标签的碎片（下标/
    字体切换产生的相邻节点）在 x 序中必然相邻（碎片间隙 ≤8pt，塞不进
    任何其它不重叠的标签）。des 的可见串落在候选串集合里 = 已渲染。

    B21-3：band_tol 6.0→2.0——l=/a= 排版下同一基线带会挤进多个标签
    （RC 下标、其他元件的 l= 值），6pt 容差把它们链进同一带后按 x
    交错，连续拼接不再包含 "C2"（G17 实测）；基号+下标的基线差实测
    恒 ~0.9pt，2.0pt 容差同带保碎片、异带防交错。
    """
    recs = sorted(records, key=lambda r: (r["_y"], r["_x0"]))
    bands = []
    for rec in recs:
        if bands and abs(rec["_y"] - bands[-1][2]) <= band_tol:
            bands[-1][1].append(rec)
            bands[-1][2] = rec["_y"]
        else:
            bands.append([rec["_y"], [rec], rec["_y"]])
    out = set()
    for _y, group, _last in bands:
        group.sort(key=lambda r: r["_x0"])
        n = len(group)
        for i in range(n):
            for ln in (1, 2, 3, 4):
                if i + ln > n:
                    break
                text = "".join(r["text"] for r in group[i:i + ln])
                out.add(_norm_text(text))
    return out


def lint_labels_plan(plan, drawing, text_svg_path, scale):
    """门 E（B20 计划盒版）：三条 lint 的盒源 = 计划盒（实测宽度校准），
    SVG 侧交叉验证旋转角与结点圆；存在性走行流包含检查。

    计划盒比 SVG 字形组盒更忠实：后者带 ±0.1~0.3cm 字号填充与幽灵组/
    碎片化假象（B20 探针实测）。判据本身不变：
      label-rotated        SVG 任意文本节点 |角度| > 1°
      label-on-dot         计划盒到结点圆（SVG 圆仿射回引擎）< 0.12 格
      label-label-overlap  计划盒两两相交（pad 0）
    返回 (findings, dots_engine, plan)。
    """
    findings = []
    records = extract_glyph_records(text_svg_path)
    for rec in records:
        if abs(rec["angle"]) > 1.0:
            findings.append({
                "lint": "label-rotated", "level": "blocker",
                "detail": "标签 %r 旋转 %.1f°（应恒水平）"
                          % (rec["text"], rec["angle"]),
                "where": [round(rec["pt"][0], 1),
                          round(rec["pt"][1], 1)]})

    svg_data = oracle.parse_svg(str(text_svg_path))
    seen = []
    for c in svg_data["circles"]:
        if 1.3 * scale <= c["r"] <= 2.0 * scale:
            if all(math.hypot(c["c"][0] - p[0], c["c"][1] - p[1]) > 1.0
                   for p in seen):
                seen.append(c["c"])
    dots_svg = seen
    dots_engine = labels_layer.junction_dots(drawing)

    # SVG(pt) → 引擎(格) 仿射：由结点圆的跨度比解 a、c（y 翻转），平移取
    # 残差中位数；残差过大（>0.05 格）则跳过 on-dot 检查（不误报）
    xs_svg = [p[0] for p in dots_svg]
    ys_svg = [p[1] for p in dots_svg]
    xs_eng = [p[0] for p in dots_engine]
    ys_eng = [p[1] for p in dots_engine]
    a = c = None
    if len(dots_svg) >= 2 and max(xs_svg) - min(xs_svg) > 1e-6 \
            and max(xs_eng) - min(xs_eng) > 1e-6:
        a = (max(xs_eng) - min(xs_eng)) / (max(xs_svg) - min(xs_svg))
    if len(dots_svg) >= 2 and max(ys_svg) - min(ys_svg) > 1e-6 \
            and max(ys_eng) - min(ys_eng) > 1e-6:
        c = -((max(ys_eng) - min(ys_eng)) / (max(ys_svg) - min(ys_svg)))
    if a is not None and c is not None:
        bs = sorted(xe - a * xp for xe, xp in zip(xs_eng, xs_svg))
        bd = sorted(ye - c * yp for ye, yp in zip(ys_eng, ys_svg))
        b = bs[len(bs) // 2]
        d = bd[len(bd) // 2]
        res = max(min((math.hypot(a * xp + b - xe, c * yp + d - ye))
                      for xe, ye in dots_engine) for xp, yp in dots_svg)
        if res > 0.05:
            a = None     # 标定失败 → 跳过 on-dot（不误报）
    else:
        a = None

    def box_dist(pt, box):
        x, y = pt
        x0, y0, x1, y1 = box
        dx = max(x0 - x, 0.0, x - x1)
        dy = max(y0 - y, 0.0, y - y1)
        return math.hypot(dx, dy)

    if a is not None:
        dots_eng_pts = [(a * xp + b, c * yp + d) for xp, yp in dots_svg]
        for lb in plan:
            box = lb["box"]
            for dp in dots_eng_pts:
                if box_dist(dp, box) < 0.12:
                    findings.append({
                        "lint": "label-on-dot", "level": "blocker",
                        "detail": "标签 %r 与结点圆 (%.1f,%.1f) 距离 <0.12 格"
                                  % (lb["vis"], dp[0], dp[1]),
                        "where": [round(dp[0], 3), round(dp[1], 3)]})
    # 引擎侧 on-dot（无需仿射，恒可用）：junction_dots vs 计划盒。
    # 正常计划构造期已保证 ≥0.25，不会误发；fault 注入（MUT-V2）靠它必红。
    for lb in plan:
        box = lb["box"]
        for dp in dots_engine:
            if box_dist(dp, box) < 0.12:
                findings.append({
                    "lint": "label-on-dot", "level": "blocker",
                    "detail": "标签 %r 与结点圆 (engine %.2f,%.2f) 距离 <0.12 格"
                              % (lb["vis"], dp[0], dp[1]),
                    "where": [round(dp[0], 3), round(dp[1], 3)]})
    for i in range(len(plan)):
        for j in range(i + 1, len(plan)):
            if _boxes_overlap(plan[i]["box"], plan[j]["box"]):
                findings.append({
                    "lint": "label-label-overlap", "level": "blocker",
                    "detail": "标签 %r 与 %r 盒相交"
                              % (plan[i]["vis"], plan[j]["vis"]),
                    "where": [round(plan[i]["pos"][0], 3),
                              round(plan[i]["pos"][1], 3)]})
    return findings, dots_engine, plan


def lint_labels(text_svg_path, scale, cell_cm=1.0):
    """三条标注 lint：label-rotated / label-on-dot / label-label-overlap。

    dots 取自同一 text-SVG 的 r≈1.6·scale 实心圆；距离阈值 0.12 格
    （格 = 编译时的 cell_cm 换算到 pt）。
    返回 findings [{lint, detail, where}]。
    """
    labels = extract_text_labels(text_svg_path)
    svg_data = oracle.parse_svg(str(text_svg_path))
    # 同一结点圆可能被 fill+stroke 双路径各报一次：按位置去重
    seen_dots = []
    for c in svg_data["circles"]:
        if 1.3 * scale <= c["r"] <= 2.0 * scale:
            if all(math.hypot(c["c"][0] - p[0], c["c"][1] - p[1]) > 1.0
                   for p in seen_dots):
                seen_dots.append(c["c"])
    dots = seen_dots
    cell_pt = cell_cm * PT_PER_CM * scale
    on_dot_tol = 0.12 * cell_pt
    findings = []

    def box_dist(pt, box):
        x, y = pt
        x0, y0, x1, y1 = box
        dx = max(x0 - x, 0.0, x - x1)
        dy = max(y0 - y, 0.0, y - y1)
        return math.hypot(dx, dy)

    def boxes_overlap(b1, b2):
        return (b1[0] < b2[2] and b2[0] < b1[2]
                and b1[1] < b2[3] and b2[1] < b1[3])

    for lb in labels:
        if abs(lb["angle"]) > 1.0:
            findings.append({
                "lint": "label-rotated", "level": "blocker",
                "detail": "标签 %r 旋转 %.1f°（应恒水平）" % (lb["text"],
                                                             lb["angle"]),
                "where": [round(lb["pt"][0], 1), round(lb["pt"][1], 1)]})
        for dc in dots:
            if box_dist(dc, lb["box"]) < on_dot_tol:
                findings.append({
                    "lint": "label-on-dot", "level": "blocker",
                    "detail": "标签 %r 与结点圆 (%.1f,%.1f) 距离 <0.12 格"
                              % (lb["text"], dc[0], dc[1]),
                    "where": [round(dc[0], 1), round(dc[1], 1)]})
    for i in range(len(labels)):
        for j in range(i + 1, len(labels)):
            if boxes_overlap(labels[i]["box"], labels[j]["box"]):
                findings.append({
                    "lint": "label-label-overlap", "level": "blocker",
                    "detail": "标签 %r 与 %r 盒相交"
                              % (labels[i]["text"], labels[j]["text"]),
                    "where": [round(labels[i]["pt"][0], 1),
                              round(labels[i]["pt"][1], 1)]})
    return findings, labels, dots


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
def _calibrate_by_dots(tex_dots_raw, svg_dots, K):
    """圆点锚点 + 最近邻最大残差。返回 (res, sign, ex, ey)。"""
    tex_dots = sorted(tex_dots_raw, key=lambda p: (p[1], p[0]))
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
                    res = max(res, min(math.hypot(px - sx, py - sy)
                                       for sx, sy in svg_dots))
                sols.append((res, sign, ex, ey))
    return min(sols)


def _calibrate_by_ends(td, svg_data, K, tol=0.08):
    """无 dot 时的标定（B21-4）：tex 全端点 ↔ SVG 线段端点多数表决。

    块图（L/F 族）常常没有结点圆点，dot 标定直接失败 → oracle 判不了。
    这里用已知的 K（cm→pt）与端点重合度投票解 (ex, ey, sign)，
    判定口径（TOL/1px）不变，只补"标定"这一环。
    """
    svg_raw = []
    for seg in svg_data["segments"]:
        svg_raw.append(seg["p1"])
        svg_raw.append(seg["p2"])
    tex_pts = sorted({(round(p[0], 6), round(p[1], 6))
                      for p in td["all_pts"]})
    if not svg_raw or not tex_pts:
        return None
    q = 2.0 * tol
    index = {}
    seen = set()
    svg_pts = []
    for s in svg_raw:
        key = (round(s[0] / tol), round(s[1] / tol))
        if key in seen:
            continue
        seen.add(key)
        svg_pts.append(s)
        index.setdefault((int(math.floor(s[0] / q)),
                          int(math.floor(s[1] / q))), []).append(s)

    def hit(px, py):
        bx, by = int(math.floor(px / q)), int(math.floor(py / q))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for s in index.get((bx + dx, by + dy), ()):
                    if abs(px - s[0]) <= tol and abs(py - s[1]) <= tol:
                        return True
        return False

    best = None
    for sign in (1.0, -1.0):
        for t0 in tex_pts:
            for s0 in svg_pts:
                ex = s0[0] - K * t0[0]
                ey = s0[1] - sign * K * t0[1]
                inl = 0
                for t in tex_pts:
                    if hit(ex + K * t[0], ey + sign * K * t[1]):
                        inl += 1
                if best is None or inl > best[0]:
                    best = (inl, sign, ex, ey)
    if best is None or best[0] < max(4, int(round(0.6 * len(tex_pts)))):
        return None
    _inl, sign, ex, ey = best
    return 0.0, sign, ex, ey


def build_sidecar(drawing, td, svg_data, scale):
    """解析 tex 坐标 + SVG 圆点解仿射，产出 oracle geometry sidecar。

    仿射：x_svg = ex + K*x_cm；y_svg = ey 加减 K*y_cm，K = PT_PER_CM*scale。
    两组点按 (y,x) 规范排序逐一配对，y 翻转两个假设取残差小者并全体复核。
    """
    K = PT_PER_CM * scale
    svg_dots = [c["c"] for c in svg_data["circles"]
                if 1.45 * scale <= c["r"] <= 1.75 * scale]
    if len(td["dots"]) >= 2 and len(svg_dots) >= len(td["dots"]):
        res, sign, ex, ey = _calibrate_by_dots(td["dots"], svg_dots, K)
        if res > 1.2 * scale:
            return None, "仿射残差 %.2fpt 过大（sign=%+g）" % (res, sign)
    else:
        # B21-4：无结点圆点的块图（L/F 族）没有 dot 可标定，改用
        # "tex 全部端点 ↔ SVG 线段端点"多数表决解仿射（K 已知，判定口径不变）。
        calib = _calibrate_by_ends(td, svg_data, K)
        if calib is None:
            return None, ("标定失败：tex 圆点 %d / SVG 候选圆 %d，"
                          "端点表决亦无多数"
                          % (len(td["dots"]), len(svg_dots)))
        res, sign, ex, ey = calib

    def M(p):
        return (ex + K * p[0], ey + sign * K * p[1])

    def rect(r):
        p1 = M((min(r[0], r[2]), min(r[1], r[3])))
        p2 = M((max(r[0], r[2]), max(r[1], r[3])))
        return [min(p1[0], p2[0]), min(p1[1], p2[1]),
                abs(p2[0] - p1[0]), abs(p2[1] - p1[1])]

    pins, bodies, block_rects, block_types = [], [], [], []
    dev_pin_pts = []
    for dev in drawing.get("devices", []):
        for idx, pin in enumerate(dev["pins"]):
            dev_pin_pts.append((pin,
                                dev["a_node"] if idx == 0 else dev["b_node"],
                                dev["name"], str(idx + 1)))
    # B21-4：块图（L/F 族）没有 2 端器件，RANSAC 若只拿器件引脚当锚点会
    # 退化为 (0,0) 平移 → 块端子整体偏 1 格 → oracle 假悬空。把块端子也纳入
    # 候选锚点集（它们同样以 `\draw (tpos) -- (bname.anchor)` 出现在 tex 里）。
    eng_pin_pts = [q for q, _n, _m, _p in dev_pin_pts]
    for blk in drawing.get("blocks", []):
        for _tname, tpos in blk.get("terminals", {}).items():
            eng_pin_pts.append(tpos)
    # engine→tex 刚性偏移 RANSAC：tex 端点 t ↔ engine 点 q 满足
    # t = (qx - ox, oy - qy)。取内点最多的假设（多数表决），
    # emitter 若对个别元件错位，该元件引脚自然悬空 → oracle 红。
    tex_ends = []
    for p1, p2, _b in td["devices"]:
        tex_ends.extend((p1, p2))
    for _n, c, _e in td["node_leads"]:
        tex_ends.append(c)
    # B21-4：块图（L/F 族）td["devices"]/node_leads 都是空的，若只取这两处，
    # 锚点集为空 → RANSAC 退化成 (0,0) 平移 → 全部引脚偏 1 格。走线端点
    # (all_pts) 是唯一可靠的公共点集，必须纳入。
    tex_ends.extend(td.get("all_pts") or [])
    tex_ends = list({(round(p[0], 6), round(p[1], 6)) for p in tex_ends})
    best_inl, best_oxoy = -1, (0.0, 0.0)
    for q0 in eng_pin_pts:
        for t0 in tex_ends:
            ox = q0[0] - t0[0]
            oy = q0[1] + t0[1]
            inl = 0
            for q in eng_pin_pts:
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
        block_types.append(blk.get("type"))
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
    # B21-4：真实 PORT 元件也要进 pins（mpl 几何侧车本来就有端口引脚）。
    # 缺了它，oracle 只能靠"分量数"间接看端口，端口落在块端子上这种零长
    # 连接在引脚级完全不可见（MUT-W21-b 无法变红）。
    # port_names 只是给节点补标注，不是额外引脚，故不进 pins。
    for port in drawing.get("ports") or []:
        if not port.get("pin") or "node" not in port:
            continue
        pp = M(E(port["pos"]))
        pins.append({"name": str(port["name"]), "pin": "1",
                     "node": str(port["node"]), "x": pp[0], "y": pp[1]})
    if not bodies and block_rects:
        # B21-4：块图（L/F 族）没有 2 端器件本体盒，而 oracle 只有在 bodies
        # 非空时才剔除字形笔画。不登记的话，块框笔画会被当成独立走线分量，
        # "分量数 < 网表节点数" 这条短接判据整体失真（端口零长连接漏判）。
        # 端点落在块端子上的线段仍由 oracle 保留，所以不影响真导线。
        bodies = [{"rect": r} for r in block_rects]
    return {
        "pins": pins, "bodies": bodies, "block_rects": block_rects,
        "block_types": block_types,
        "bboxes": [],       # 字形包络：tikz 侧不剔除（与 mpl 侧车字段对齐）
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


def _norm_text(s):
    """标签可见文本归一（匹配用）：只留字母数字与 Ωμ。"""
    s = (s or "").replace("Ω", "Ω")
    return "".join(ch for ch in s if ch.isalnum() or ch in "Ωμ")


def _boxes_overlap(b1, b2):
    """(x0,y0,x1,y1) 盒相交（pad 0）——与 sch_lint/_rect_overlap 同义。"""
    return (b1[0] < b2[2] and b2[0] < b1[2]
            and b1[1] < b2[3] and b2[1] < b1[3])


def run_case(item_id, verbose=True):
    rep = {"case": item_id, "stages": [], "ok": False}
    # B21-5：菱形桥式模板（_embed_bridge_diamond）只处理两端件负载，
    # 会丢弃 IC/U 等多端块（G22 的 7805 因此消失）。仅 G12 无块、可安全
    # 走菱形；其余含桥式的图（G22）走 ladder（_embed_core 会 place_blocks）。
    # 与 tikz_symbol_cases.build 同口径。
    bs = "diamond" if item_id == "G12" else None
    spec, elements, drawing = build_drawing(item_id, pitch=2.0,
                                            bridge_style=bs)
    target = float(spec.get("size_cm") or 9.0)

    # B20：标签决策唯一层，单遍发射。旧的"实测盒回灌迭代"（B19-4 §3B）
    # 随 l=/a= 一并退役——显式 \node 坐标不再有不可预测的渲染几何，
    # 两遍实测反而会制造两后端测量差分、破坏 backend parity。
    tex = emit_tikz(drawing, spec)
    rep["label_rounds"] = 1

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

    # 门 E（B20 计划盒版）：三条 lint 盒源 = 计划盒（实测宽度校准），
    # SVG 交叉验证旋转角与结点圆。旧 SVG 字形组盒带幽灵组/碎片化假象
    # （±0.1~0.3cm 字号填充），统一层之后计划盒才是两后端共同的真相。
    plan = labels_layer.place_labels(drawing, spec)
    findings_e, _dots_e, _plan = lint_labels_plan(
        plan, drawing, _resolve_out(info["text_svg"]), info["scale"])
    rep["label_lint"] = findings_e
    rep["label_count"] = len(plan)

    # 门 E-2（B19-5 §2A3）：位号逐元件核。尺子从"数标签条数"换成
    # "drawing 里每个元件（含三端块）的名字必须以可见标签出现在发射的
    # .tex 数学模式里，且渲染进 text-SVG"——数总数会把三端件漏成自洽
    # （18×2=36，三个三极管一个不查）。
    expected_names = ([d["name"] for d in drawing.get("devices", [])]
                      + [b["name"] for b in drawing.get("blocks", [])])
    des_vis = {_norm_text(labels_layer.vis_text(labels_layer.des_tex(n)))
               for n in expected_names}
    emitted_vis = {_norm_text(labels_layer.vis_text(t))
                   for t in re.findall(r"\$[^$]+\$", tex)}
    # E2 渲染侧：相邻连接串集合（抗碎片化——下标/字体切换的碎片节点
    # 按 x 相邻拼接后与 des 相等；碎片盒方案会假漏 RC1/RE1 等）
    # B21-3：band_tol=2.0（l=/a= 排版同带多标签防交错，理由见 _band_stream）
    rendered = _band_stream(
        extract_glyph_records(_resolve_out(info["text_svg"])), band_tol=2.0)
    rep["des_expected"] = len(expected_names)
    rep["des_missing"] = sorted(des_vis - emitted_vis)
    rep["des_missing_svg"] = sorted(
        n for n in expected_names
        if _norm_text(labels_layer.vis_text(labels_layer.des_tex(n)))
        not in rendered)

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
    if findings_e:
        reds.append("E 标注 lint ×%d: %s" % (
            len(findings_e),
            "; ".join("%s(%s)" % (f["lint"], f["text"] if "text" in f
                                  else f["detail"][:24])
                      for f in findings_e[:4])))
    if rep["des_missing"]:
        reds.append("E2 位号缺失 ×%d: %s" % (len(rep["des_missing"]),
                                             ", ".join(rep["des_missing"])))
    if rep["des_missing_svg"]:
        reds.append("E2 渲染缺位号 ×%d: %s"
                    % (len(rep["des_missing_svg"]),
                       ", ".join(rep["des_missing_svg"])))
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
        print("  E 标注: %s" % ("绿（%d 个标签）" % rep["label_count"]
                                if not findings_e else
                                "红 %s" % [(f["lint"], f["detail"][:40])
                                           for f in findings_e[:4]]))
        print("  E2 位号: 期望 %d 个，%s"
              % (rep["des_expected"],
                 "绿（逐个核过）" if not (rep["des_missing"]
                                         or rep["des_missing_svg"])
                 else "红 缺 %s / 渲染缺 %s" % (rep["des_missing"],
                                               rep["des_missing_svg"])))
        print("  oracle: %s" % (
            "绿" if rep["oracle"]["ok"] else
            "红 %s" % [(m["kind"], m["detail"][:50])
                       for m in rep["oracle"]["mismatch"][:3]]))
        print("  png: %s (%dpx)" % (info["png"], info["png_w"]))
    return rep


def run_mutations(verbose=True):
    """先红后绿证明：注入变异（各自单独跑），必须各自报红。

    B20：注入机制从 l=/a=（已退役）换成共享层 fault 钩子，lint 靶子不变。
    MUT-V1  G12 D1 位号带 rotate=45      → label-rotated 必报
    MUT-V2  G12 C  强制 left 面（顶点圆） → label-on-dot 必报
    MUT-V3  G17 R21 强制 right 面         → label-label-overlap 必报
    MUT-V4  G1  Q1 位号不发射（B19-5）   → E2 位号缺失必报
    """
    specs_muts = [
        ("MUT-V1", "G12", {"D1": "rot45"}, "label-rotated"),
        ("MUT-V2", "G12", {"C": "face:left"}, "label-on-dot"),
        ("MUT-V3", "G17", {"R21": "face:right"}, "label-label-overlap"),
        ("MUT-V4", "G1", {"Q1": "nodes"}, "des-missing"),
    ]
    out = {}
    for mname, item_id, faults, expect in specs_muts:
        spec, elements, drawing = build_drawing(item_id, pitch=2.0,
                                                bridge_style="diamond")
        tex = emit_tikz(drawing, spec, faults=faults)
        # E2 位号核（B19-5 §2A3）：与 run_case 同一把尺——.tex 数学标签
        # 逐元件核对，不数总数。
        expected_names = ([d["name"] for d in drawing.get("devices", [])]
                          + [b["name"] for b in drawing.get("blocks", [])])
        des_vis = {_norm_text(labels_layer.vis_text(labels_layer.des_tex(n)))
                   for n in expected_names}
        emitted_vis = {_norm_text(labels_layer.vis_text(t))
                       for t in re.findall(r"\$[^$]+\$", tex)}
        des_missing = sorted(des_vis - emitted_vis)
        stem = item_id + "_" + mname.replace("-", "_")
        info = compile_tikz(tex, stem, float(spec.get("size_cm") or 9.0),
                            final=False)
        plan_m = labels_layer.place_labels(drawing, spec, faults=faults)
        findings, _dots, _p = lint_labels_plan(plan_m, drawing,
                                               info["pass1_text_svg"],
                                               info["scale"])
        kinds = sorted({f["lint"] for f in findings})
        ok = (expect in kinds) or (expect == "des-missing"
                                   and bool(des_missing))
        out[mname] = {"expect": expect, "fired": kinds,
                      "des_missing": des_missing, "ok": ok,
                      "n_findings": len(findings), "n_labels": len(plan_m)}
        if verbose:
            print("  %s (%s %s): 预期 %s → 实报 %s 缺位号 %s  %s" % (
                mname, item_id,
                ",".join("%s=%s" % kv for kv in faults.items()),
                expect, kinds, des_missing, "✅" if ok else "❌"))
            for f in findings[:3]:
                print("      - %s: %s" % (f["lint"], f["detail"][:56]))
    return out


def main(argv):
    if "--mutations" in argv:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        res = run_mutations()
        ok = all(v["ok"] for v in res.values())
        with open(_resolve_out(OUT_DIR / "tikz_mutations_report.json"),
                  "w", encoding="utf-8") as fh:
            json.dump(res, fh, ensure_ascii=False, indent=1)
        print("== MUTATIONS:", "PASS" if ok else "FAIL", "==")
        return 0 if ok else 1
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
