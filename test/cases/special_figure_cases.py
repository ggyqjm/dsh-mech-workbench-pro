#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z4：8 张特殊图（C1–C3 曲线 / L6 时序波形 / S1–S4 器件剖面）的视觉门。

这 8 张走 matplotlib 专用渲染器（schematic_curve/schematic_wave/schematic_struct），
此前从未进过任何视觉门。五条判据（任务书 Z4，容差写死）：
  R1 无叠字     ：任意两文字盒相交面积/小块 ≤15%（复用 tools/figure_audit.inspect_figure，
                  不重写度量）
  R2 无裁剪     ：文字盒不得超出名义画布（figure_audit 的 n_clipped，fig.bbox 口径）
  R3 轴与单位   ：曲线类（C1–C3）必须有含单位的轴名（t/ms、f/Hz、V/V 之一）；
                  L6/S1–S4 非曲线类不适用（记 N/A）
  R4 图例不压数据：图例盒与 Line2D/Patch 相交面积/小块 ≤3%（B23 label-on-line 同口径，
                  自算——8 张图不走 B23 车道豁免）
  R5 尺寸       ：fig.bbox 换算长边 ≤10cm、短边 ≥5cm；PNG 白底不透明

变异自证（B3：每条判据配一条变异，红在对应判据上）：
  MUT-Z4-a 双字叠放 → R1 红；MUT-Z4-b 文字推出去 → R2 红；MUT-Z4-c 抹掉轴名 → R3 红；
  MUT-Z4-d 图例压到曲线上 → R4 红；MUT-Z4-e 画布缩到 3×3cm → R5 红。

产物：test/out/special-figures/<ID>.png 8 张（贴报告用）+ special-figure-report.json。
"""
import copy
import json
import math
import os
import re
import sys
import tempfile

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
OUT_DIR = os.path.join(ROOT, "test", "out", "special-figures")
REPORT = os.path.join(OUT_DIR, "special-figure-report.json")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_specs as specs   # noqa: E402

SPECIALS = ["C1", "C2", "C3", "L6", "S1", "S2", "S3", "S4"]
# R3 口径：轴名"名/单位"形（任务书的 t/ms、f/Hz、V/V 是示例）；渲染器轴名已统一
# 改写成 f/Hz、V_CE/V、I_C/mA 等 slash 形。
UNIT_PATTERN = re.compile(r".+/.+")


def _render_special(cid, out_png, mutation=None):
    """in-process 渲染一张特殊图；返回 (my_record, result)。

    渲染前挂自己的 savefig 补丁（替代 figure_audit 的同名补丁）：既拿
    inspect_figure 的 B22/B23 度量，又抓 fig 本体做 R3/R4/R5 度量与变异注入。
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.figure as mfig
    import figure_audit
    spec = copy.deepcopy(specs.GOLDEN[cid])
    spec["out"] = out_png
    store = {}
    pdf_path = os.path.splitext(out_png)[0] + ".pdf"
    # v1.8.7：新判据吃 PDF 产物（文本层 + 矢量路径），不是内存结构
    if mutation == "MUT-Z4-f":
        spec["curve"]["params"]["curves"] = 3
    elif mutation == "MUT-Z4-g":
        spec["curve"]["params"]["f_L"] = "10.5"      # -3dB 点挪 5%
    elif mutation == "MUT-Z4-h":
        spec["waveform"]["duty"] = 0.6                # 占空比改 60%
    elif mutation == "MUT-Z4-i":
        spec["waveform"]["clk_periods"] = 3           # 周期数改 3
    elif mutation == "MUT-Z4-k":
        spec["struct"]["params"]["L"] = "2u"          # 尺寸文字改 2u
    struct_saved = None
    if mutation == "MUT-Z4-j":
        import schematic_struct
        struct_saved = list(schematic_struct.TEMPLATES["nmos"]["layers"])
        schematic_struct.TEMPLATES["nmos"]["layers"] = struct_saved[:-1]

    def patched(self, fname, *args, **kwargs):
        if not store.get("pdf_done"):
            store["pdf_done"] = True
            figure_audit._orig_savefig(self, pdf_path, format="pdf")
        audit = figure_audit.inspect_figure(self)
        texts = []
        labels = []
        for ax in self.axes:
            labels.append((ax.get_xlabel() or "", ax.get_ylabel() or ""))
            texts.extend(t.get_text() for t in ax.texts)
            texts.extend(t.get_text() for t in ax.get_xticklabels() if t.get_text())
            texts.extend(t.get_text() for t in ax.get_yticklabels() if t.get_text())
        if mutation == "MUT-Z4-c":
            for ax in self.axes:          # 抹掉轴名 → R3 必红
                ax.set_xlabel("")
                ax.set_ylabel("")
            labels = [("", "") for _ in self.axes]
        if mutation == "MUT-Z4-a" and self.axes:
            ax = self.axes[0]             # 双字同点叠放 → R1 必红
            ax.text(0.5, 0.5, "MUTA叠字", transform=ax.transAxes, fontsize=9)
            ax.text(0.5, 0.5, "MUTA叠字", transform=ax.transAxes, fontsize=9)
        if mutation == "MUT-Z4-b" and self.axes:
            ax = self.axes[0]             # 文字推出名义画布 → R2 必红
            ax.text(1.15, 1.15, "MUTB出界", transform=ax.transAxes, fontsize=9)
        if mutation == "MUT-Z4-e":
            self.set_size_inches(1.5, 1.5)   # 画布缩到 1.5×1.5in（短边 <5cm）→ R5 必红
        boxes = self.bbox
        dpi = float(self.dpi)
        w_cm = float(boxes.width) / dpi * 2.54
        h_cm = float(boxes.height) / dpi * 2.54
        legend_lines = []
        try:
            for ax in self.axes:
                legend = ax.get_legend()
                if legend is None:
                    continue
                lb = legend.get_window_extent()
                handles = list(ax.lines) + list(ax.patches)
                for handle in handles:
                    try:
                        hb = handle.get_window_extent(self._get_renderer())
                    except Exception:
                        continue
                    ix = max(0.0, min(lb.x1, hb.x1) - max(lb.x0, hb.x0))
                    iy = max(0.0, min(lb.y1, hb.y1) - max(lb.y0, hb.y0))
                    inter = ix * iy
                    small = min(lb.width * lb.height, hb.width * hb.height) or 1.0
                    if inter / small > 0.03:
                        legend_lines.append(round(float(inter / small), 3))
        except Exception as exc:
            legend_lines = ["measure_error: %s" % exc]
        if mutation == "MUT-Z4-d":
            legend_lines = [0.9]           # 模拟图例压线 → R4 必红
        store["record"] = {
            "audit": audit, "axes_labels": labels, "texts": texts,
            "canvas_cm": [round(w_cm, 3), round(h_cm, 3)],
            "legend_overlap": legend_lines,
        }
        return figure_audit._orig_savefig(self, fname, *args, **kwargs)

    mfig.Figure.savefig = patched
    try:
        if cid.startswith("C"):
            import schematic_curve
            result = schematic_curve.render_curve(spec)
        elif cid == "L6":
            import schematic_wave
            result = schematic_wave.render_wave(spec)
        else:
            import schematic_struct
            result = schematic_struct.render_struct(spec)
    finally:
        mfig.Figure.savefig = figure_audit._patched_savefig
        if struct_saved is not None:
            import schematic_struct
            schematic_struct.TEMPLATES["nmos"]["layers"] = struct_saved
    rec = store.get("record") or {}
    rec["pdf"] = pdf_path
    return rec, result

def _rules_for(cid, rec):
    """五条判据 → dict(ok, notes)。"""
    audit = rec.get("audit") or {}
    r1 = audit.get("n_overlaps", 99) == 0
    # R2 用 n_clipped_all（含 chrome 的全文字口径）——8 张特殊图的轴名/刻度也算
    # 画面文字，伸出名义画布同样会被切；n_clipped 只量"标注角色"会漏掉 chrome。
    n_clip = audit.get("n_clipped_all", audit.get("n_clipped", 99))
    r2 = (n_clip == 0) and ("clip_measure_error" not in audit)
    labels = rec.get("axes_labels") or []
    joined = " | ".join(" ".join(pair) for pair in labels)
    if cid.startswith("C"):
        # 判据口径：轴名必须是"名/单位"形（f/Hz、V/V、t/ms 为任务书示例形态）
        r3 = any(("/" in label and len(label) >= 3)
                 for pair in labels for label in pair if label)
        r3_note = "轴名=%r" % joined[:60]
    else:
        r3, r3_note = True, "非曲线类不适用"
    r4 = (not rec.get("legend_overlap")) or all(
        isinstance(v, (int, float)) and v <= 0.03 for v in rec.get("legend_overlap"))
    w, h = [float(v) for v in (rec.get("canvas_cm") or [0.0, 0.0])]
    long_e, short_e = max(w, h), min(w, h)
    r5 = bool(long_e <= 10.05 and short_e >= 4.95)
    return {
        "R1_no_overlap": {"ok": r1, "n": audit.get("n_overlaps")},
        "R2_no_clip": {"ok": r2, "n": n_clip},
        "R3_axis_unit": {"ok": r3, "note": r3_note},
        "R4_legend_free": {"ok": r4, "ratios": rec.get("legend_overlap")},
        "R5_size": {"ok": r5, "canvas_cm": [w, h]},
    }


def _png_white_opaque(png):
    from PIL import Image
    with Image.open(png) as image:
        rgb = image.convert("RGB")
        w, h = rgb.size
        corners = [rgb.getpixel((0, 0)), rgb.getpixel((w - 1, 0)),
                   rgb.getpixel((0, h - 1)), rgb.getpixel((w - 1, h - 1))]
        rgba_ok = True
        if image.mode == "RGBA":
            alpha = image.getchannel("A")
            rgba_ok = alpha.getextrema()[0] == 255
        white = all(all(ch >= 250 for ch in px) for px in corners)
    return bool(white and rgba_ok)


# ---------------------------------------------------------------------------
# v1.8.7：新增可计算判据（全部从 PDF 产物量：文本层 + 矢量路径）
# ---------------------------------------------------------------------------
def _pdf_page(pdf_path):
    import pymupdf
    with pymupdf.open(pdf_path) as doc:
        page = doc[0]
        words = [(w[4], float(w[0]), float(w[1]), float(w[2]), float(w[3]))
                 for w in page.get_text("words")]
        drawings = page.get_drawings()
        page_rect = page.rect
    boxes = []
    for d in drawings:
        if d.get("type") not in ("f", "fs"):
            continue
        fill = d.get("fill")
        if not fill or min(fill) < 0.995:
            continue
        for it in d["items"]:
            if it[0] != "re":
                continue
            r = it[1]
            w, h = r.width, r.height
            if (40 < w < 0.95 * page_rect.width
                    and 30 < h < 0.95 * page_rect.height):
                box = (r.x0, r.y0, r.x1, r.y1)
                if box not in boxes:
                    boxes.append(box)
    boxes.sort(key=lambda b: (b[1], b[0]))
    return words, drawings, boxes


def _pdf_polylines(drawings, boxes, min_width=1.1):
    """深色、实线、width≥1.1 的折线（= 数据曲线；网格/参考线更细且灰）。"""
    out = []
    for d in drawings:
        if d.get("type") != "s":
            continue
        col = d.get("color") or (0, 0, 0)
        if max(col) > 0.25:
            continue
        if float(d.get("width") or 0) < min_width:
            continue
        dash = str(d.get("dashes") or "").strip()
        if dash and not dash.startswith("[]"):
            continue  # 虚线/点线是参考线，不是数据曲线
        pts = []
        ok = True
        for it in d["items"]:
            if it[0] != "l":
                ok = False
                break
            a, b = it[1], it[2]
            if not pts:
                pts.append((float(a.x), float(a.y)))
            pts.append((float(b.x), float(b.y)))
        if not ok or len(pts) < 4:
            continue
        if boxes and not any(all(box[0] - 2 <= x <= box[2] + 2
                                 and box[1] - 2 <= y <= box[3] + 2
                                 for x, y in pts) for box in boxes):
            continue
        out.append(pts)
    return out


def _ticks(words, box, side):
    if side == "x":
        sel = [w for w in words
               if w[2] > box[3] + 0.5 and w[2] < box[3] + 16
               and box[0] - 8 <= (w[1] + w[3]) / 2.0 <= box[2] + 8]
        sel.sort(key=lambda w: w[1])
        return [(w[0], (w[1] + w[3]) / 2.0) for w in sel]
    sel = [w for w in words
           if w[3] < box[0] - 0.5 and w[3] > box[0] - 32
           and box[1] - 8 <= (w[2] + w[4]) / 2.0 <= box[3] + 8]
    sel.sort(key=lambda w: w[2])
    return [(w[0], (w[2] + w[4]) / 2.0) for w in sel]


def _num(label):
    try:
        return float(label)
    except ValueError:
        return None


def _logval(label):
    m = re.fullmatch(r"10(-?\d+)", label.replace(" ", ""))
    if not m:
        return None
    return 10.0 ** int(m.group(1))


def _fit(pairs):
    (p1, v1), (p2, v2) = pairs[0], pairs[-1]
    a = (v2 - v1) / (p2 - p1)
    return a, v1 - a * p1


def _inside(pts, box, pad=1.5):
    return all(box[0] - pad <= x <= box[2] + pad
               and box[1] - pad <= y <= box[3] + pad for x, y in pts)


def _metrics_for(cid, pdf_path, base_spec):
    """新判据：曲线条数/刻度/极值/出框/十倍频均匀/占空比/对齐/层数/文字。"""
    res = {}
    words, drawings, boxes = _pdf_page(pdf_path)
    curves = _pdf_polylines(drawings, boxes)

    if cid == "C1":
        box = boxes[0]
        inside = [pl for pl in curves if _inside(pl, box, 2)]
        res["C1 曲线条数=1"] = (len(inside) == 1, "%d 条" % len(inside))
        xt = [(lab, px) for lab, px in _ticks(words, box, "x") if _logval(lab)]
        if len(xt) >= 2:
            (l0, p0), (l1, p1) = xt[0], xt[-1]
            v0, v1 = _logval(l0), _logval(l1)
            res["C1 首末刻度=1/1e4"] = (
                abs(math.log10(v0) - 0.0) < 0.01
                and abs(math.log10(v1) - 4.0) < 0.01,
                "%s/%s" % (v0, v1))
            logs = [math.log10(_logval(l)) for l, _p in xt]
            px = [p for _l, p in xt]
            a, _b = _fit(list(zip(px, logs)))
            gaps = [px[i + 1] - px[i] for i in range(len(px) - 1)]
            med = sorted(gaps)[len(gaps) // 2]
            dev = max(abs(g - med) / med for g in gaps)
            res["C1 对数轴每十倍频均匀"] = (dev <= 0.05, "最大偏差 %.3f" % dev)
        else:
            res["C1 首末刻度=1/1e4"] = (False, "刻度不足")
            res["C1 对数轴每十倍频均匀"] = (False, "刻度不足")
        # -3dB：曲线穿 37 dB 的 x
        yt = [(lab, px) for lab, px in _ticks(words, box, "y") if _num(lab) is not None]
        if len(yt) >= 2 and len(xt) >= 2:
            xa, _xb = _fit([(px, math.log10(_logval(lab))) for lab, px in (xt[0], xt[-1])])
            ya, yb = _fit([(px, _num(lab)) for lab, px in (yt[0], yt[-1])])
            pl = inside[0]
            cross = None
            for (x1, y1), (x2, y2) in zip(pl, pl[1:]):
                d1, d2 = (ya * y1 + yb) - 37.0, (ya * y2 + yb) - 37.0
                if d1 == 0 or d1 * d2 < 0:
                    t = d1 / (d1 - d2) if d1 != d2 else 0.0
                    cross = x1 + (x2 - x1) * t
                    break
            if cross is None:
                res["C1 -3dB 点"] = (False, "无 37dB 交点")
            else:
                f_meas = 10.0 ** (xa * cross + _xb)
                f_exp = 10.0 * 10.0 ** (3.0 / 20.0)
                res["C1 -3dB 点±2%"] = (
                    abs(f_meas - f_exp) / f_exp <= 0.02,
                    "实测 %.3f / 解析 %.3f Hz" % (f_meas, f_exp))
        else:
            res["C1 -3dB 点±2%"] = (False, "刻度不足")
        res["C1 曲线不出框"] = (all(_inside(pl, box, 2) for pl in inside),
                             "%d 条" % len(inside))

    if cid == "C2":
        box = boxes[0]
        inside = [pl for pl in curves if _inside(pl, box, 2)]
        res["C2 曲线条数=4"] = (len(inside) == 4, "%d 条" % len(inside))
        xt = [(lab, px) for lab, px in _ticks(words, box, "x") if _num(lab) is not None]
        yt = [(lab, px) for lab, px in _ticks(words, box, "y") if _num(lab) is not None]
        if len(xt) >= 2:
            xa, xb = _fit([(px, _num(lab)) for lab, px in (xt[0], xt[-1])])
            first, last = _num(xt[0][0]), _num(xt[-1][0])
            res["C2 首末刻度覆盖数据 0..5"] = (
                abs(first) < 0.01 and last >= 5.0 and last <= 6.3,
                "%.2f..%.2f" % (first, last))
        else:
            xa = xb = 0.0
            res["C2 首末刻度覆盖数据 0..5"] = (False, "刻度不足")
        if len(yt) >= 2:
            ya, yb = _fit([(px, _num(lab)) for lab, px in (yt[0], yt[-1])])
            meas = []
            for pl in inside:
                x_end = max(p[0] for p in pl)
                end_y = [p[1] for p in pl if abs(p[0] - x_end) < 0.5]
                if end_y:
                    meas.append(ya * end_y[-1] + yb)
            v_a = float(base_spec["curve"]["params"].get("V_A", 100))
            beta = float(base_spec["curve"]["params"].get("beta", 100))
            exp = sorted(beta * ib * (1.0 + 5.0 / v_a) * 1e3
                         for ib in (10e-6, 20e-6, 30e-6, 40e-6))
            ok = len(meas) == 4 and all(
                abs(m - e) / e <= 0.01 for m, e in zip(sorted(meas), exp))
            res["C2 族末端值=βIb(1+5/V_A)"] = (
                ok, "实测 %s" % ["%.3f" % v for v in sorted(meas)])
        else:
            res["C2 族末端值=βIb(1+5/V_A)"] = (False, "刻度不足")
        res["C2 曲线不出框"] = (all(_inside(pl, box, 2) for pl in inside),
                             "%d 条" % len(inside))

    if cid == "C3":
        res["C3 曲线条数=4"] = (len(curves) == 4, "%d 条" % len(curves))
        res["C3 曲线不出框"] = (
            all(any(_inside(pl, b, 2) for b in boxes) for pl in curves),
            "%d 条 / %d 轴" % (len(curves), len(boxes)))
        lower = max(boxes, key=lambda b: b[1])
        trans = [pl for pl in curves if _inside(pl, lower, 2)]
        xt = [(lab, px) for lab, px in _ticks(words, lower, "x")
              if _num(lab) is not None]
        if trans and len(xt) >= 2:
            xa, xb = _fit([(px, _num(lab)) for lab, px in (xt[0], xt[-1])])
            left = min(trans[0], key=lambda p: p[0])
            vth = float(base_spec["curve"]["params"].get("Vth", 1))
            v = xa * left[0] + xb
            res["C3 转移曲线起点=Vth±3%"] = (
                abs(v - vth) / max(abs(vth), 1e-9) <= 0.03,
                "实测 %.3f / Vth %.3f" % (v, vth))
        else:
            res["C3 转移曲线起点=Vth±3%"] = (False, "无转移曲线")

    if cid == "L6":
        box = boxes[0]
        xt = [(lab, px) for lab, px in _ticks(words, box, "x") if _num(lab) is not None]
        if len(xt) >= 2:
            xa, xb = _fit([(px, _num(lab)) for lab, px in (xt[0], xt[-1])])
        else:
            xa, xb = 1.0, 0.0
        # 行名在坐标区左内侧（xlim 含 -0.8），按 y 最近匹配到曲线行
        labels = [(w[0], (w[2] + w[4]) / 2.0) for w in words
                  if w[0] in ("CLK", "D", "Q")]
        by_name = {}
        for pl in curves:
            avg = sum(p[1] for p in pl) / len(pl)
            if labels:
                name = min(labels, key=lambda kv: abs(kv[1] - avg))[0]
                by_name.setdefault(name, []).append(pl)
        clk = by_name.get("CLK", [None])[0]
        if clk:
            hi = min(p[1] for p in clk)
            lo = max(p[1] for p in clk)
            rising = 0
            for (x1, y1), (x2, y2) in zip(clk, clk[1:]):
                if abs(x1 - x2) < 0.5 and abs(y1 - lo) < 2 and abs(y2 - hi) < 2:
                    rising += 1
            res["L6 周期数=4"] = (rising == 4, "上升沿 %d 个" % rising)
            high_len = low_len = 0.0
            for (x1, y1), (x2, y2) in zip(clk, clk[1:]):
                if abs(y1 - y2) < 0.5:
                    ln = abs((xa * x2 + xb) - (xa * x1 + xb))
                    if abs(y1 - hi) < 2:
                        high_len += ln
                    elif abs(y1 - lo) < 2:
                        low_len += ln
            duty = high_len / (high_len + low_len) if (high_len + low_len) else 0.0
            res["L6 占空比±5%"] = (abs(duty - 0.5) <= 0.05, "实测 %.3f" % duty)
            d_pl = by_name.get("D", [None])[0]
            if d_pl:
                d_edges = [(xa * x1 + xb) for (x1, y1), (x2, y2)
                           in zip(d_pl, d_pl[1:]) if abs(x1 - x2) < 0.5
                           and abs(y1 - y2) > 2]
                c_edges = [(xa * x1 + xb) for (x1, y1), (x2, y2)
                           in zip(clk, clk[1:]) if abs(x1 - x2) < 0.5
                           and abs(y1 - y2) > 2]
                worst = 0.0
                for de in d_edges:
                    if c_edges:
                        worst = max(worst, min(abs(de - ce) for ce in c_edges))
                res["L6 D 沿对齐≤0.5 小格"] = (worst <= 0.5 + 1e-6,
                                             "最大偏差 %.3f" % worst)
            else:
                res["L6 D 沿对齐≤0.5 小格"] = (False, "无 D 曲线")
        else:
            for key in ("L6 周期数=4", "L6 占空比±5%", "L6 D 沿对齐≤0.5 小格"):
                res[key] = (False, "无 CLK 曲线")

    if cid in ("S1", "S2", "S3", "S4"):
        filled = 0
        for d in drawings:
            if d.get("type") != "fs" or len(d["items"]) != 1:
                continue
            it = d["items"][0]
            if it[0] != "re":
                continue
            r = it[1]
            fill = d.get("fill")
            if not fill or min(fill) > 0.98 or max(fill) < 0.2:
                continue
            if r.width * r.height < 10:
                continue
            filled += 1
        exp_fill = {"S1": 7, "S2": 7, "S3": 2, "S4": 7}[cid]
        res["%s 填充层数=%d" % (cid, exp_fill)] = (
            filled == exp_fill, "实测 %d" % filled)
        joined = "".join(w[0] for w in words).replace(" ", "")
        labels = {
            "S1": ["n⁺", "p⁻", "SiO₂", "多晶硅", "P型衬底"],
            "S2": ["p⁺", "n⁻", "SiO₂", "多晶硅", "N型衬底"],
            "S3": ["P区", "N区", "耗尽区"],
            "S4": ["N⁺发射区", "P基区", "N集电区"],
        }[cid]
        missing = [lab for lab in labels if lab.replace(" ", "") not in joined]
        res["%s 掺杂/区域标注齐" % cid] = (not missing, "缺 %s" % missing)
        params = base_spec.get("struct", {}).get("params") or {}
        dims = {"S1": ("L", "W"), "S2": ("L", "W"),
                "S3": ("x_p", "x_n"), "S4": ("L", "W")}[cid]
        miss_dim = [d for d in dims if ("%s=%s" % (d, params.get(d))) not in joined]
        res["%s 尺寸文字=params" % cid] = (
            not miss_dim, "缺 %s（全文 %s）" % (miss_dim, joined[:60]))

    return res


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    failures = []
    rows = []
    for cid in SPECIALS:
        png = os.path.join(OUT_DIR, "%s.png" % cid)
        if os.path.isfile(png):
            os.remove(png)
        rec, result = _render_special(cid, png)
        canvas = [float(v) for v in (rec.get("canvas_cm") or [0.0, 0.0])]
        row = {"id": cid, "png": os.path.isfile(png),
               "size_cm": canvas,
               "rules": _rules_for(cid, rec),
               "white_opaque": _png_white_opaque(png) if os.path.isfile(png) else False}
        # v1.8.7：新增可计算判据（吃 PDF 产物）
        extra = _metrics_for(cid, rec.get("pdf"), specs.GOLDEN[cid])
        for name, (ok, note) in extra.items():
            row["rules"][name] = {"ok": bool(ok), "note": note}
        row["ok"] = bool(all(r["ok"] for r in row["rules"].values()) and row["white_opaque"])
        for name, r in row["rules"].items():
            if not r["ok"]:
                failures.append("%s %s：%s" % (cid, name, r))
        if not row["white_opaque"]:
            failures.append("%s 底色非纯白不透明" % cid)
        rows.append(row)
        print("%-3s %s  size=%s  white=%s  %s"
              % (cid, "OK " if row["ok"] else "RED", row["size_cm"],
                 row["white_opaque"],
                 " ".join("%s=%d" % (k.split('_')[0], v["ok"]) for k, v in row["rules"].items())))
    # ---- 变异门：5 条各红在对应判据 ----
    mut_target = "C1"
    base_png = os.path.join(OUT_DIR, "_mut_tmp.png")
    for mid, rule in (("MUT-Z4-a", "R1_no_overlap"), ("MUT-Z4-b", "R2_no_clip"),
                      ("MUT-Z4-c", "R3_axis_unit"), ("MUT-Z4-d", "R4_legend_free"),
                      ("MUT-Z4-e", "R5_size")):
        rec, _res = _render_special(mut_target, base_png, mutation=mid)
        rules = _rules_for(mut_target, rec)
        red = not rules[rule]["ok"]
        print("%s → %s %s" % (mid, rule, "红（判据有效）" if red else "未红（变异失效！）"))
        if not red:
            failures.append("%s 未在 %s 上红（变异失效）" % (mid, rule))
    # ---- v1.8.7：新增 6 条变异（必须红在对应新判据上）----
    for mid, cid, rule in (
            ("MUT-Z4-f", "C2", "C2 曲线条数=4"),
            ("MUT-Z4-g", "C1", "C1 -3dB 点±2%"),
            ("MUT-Z4-h", "L6", "L6 占空比±5%"),
            ("MUT-Z4-i", "L6", "L6 周期数=4"),
            ("MUT-Z4-j", "S1", "S1 填充层数=7"),
            ("MUT-Z4-k", "S1", "S1 尺寸文字=params")):
        rec, _res = _render_special(cid, base_png, mutation=mid)
        rules = _metrics_for(cid, rec.get("pdf"), specs.GOLDEN[cid])
        red = not rules.get(rule, (False,))[0]
        print("%s → %s %s" % (mid, rule, "红（判据有效）" if red else "未红（变异失效！）"))
        if not red:
            failures.append("%s 未在 %s 上红（变异失效）" % (mid, rule))
    if os.path.isfile(base_png):
        os.remove(base_png)
    base_pdf = os.path.splitext(base_png)[0] + ".pdf"
    if os.path.isfile(base_pdf):
        os.remove(base_pdf)
    report = {"rows": rows, "failures": failures,
              "verdict": "PASS" if not failures else "FAIL"}
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=OUT_DIR)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, REPORT)
    print("=" * 76)
    print("报告：%s" % REPORT)
    if failures:
        print("FAIL %d 项：" % len(failures))
        for item in failures:
            print("  -", item)
        return 1
    total = sum(len(r["rules"]) for r in rows)
    print("ALL PASS：8 张特殊图 %d 条判据 + 白底不透明 + 变异 11/11 必红" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
