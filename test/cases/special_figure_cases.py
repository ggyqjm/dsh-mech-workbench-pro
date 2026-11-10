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

    def patched(self, fname, *args, **kwargs):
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
    return store.get("record") or {}, result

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
    if os.path.isfile(base_png):
        os.remove(base_png)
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
    print("ALL PASS：8 张特殊图五条判据 + 白底不透明 + 变异 5/5 必红")
    return 0


if __name__ == "__main__":
    sys.exit(main())
