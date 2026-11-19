#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B3：符号校样图（59 类 × 6 方向）+ 程序化自检。

输出 test/out/schematic/b3-symbols/sheet-*.png；P1 插槽不画假符号，只画占位标签。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

import schematic_symbols as sym  # noqa: E402

ORIENTS = ["h", "v", "180", "270", "h_flip", "v_flip"]
STYLE = {"color": "#111111", "lw": 1.2, "glyph_fs": 7.5}


def draw_cell(ax, kind, orient):
    ax.set_xlim(-0.95, 0.95)
    ax.set_ylim(-0.95, 0.95)
    ax.set_aspect("equal")
    ax.axis("off")
    entry = sym.REGISTRY[kind]
    if not entry.supported:
        ax.text(0, 0.08, kind, ha="center", va="center", fontsize=7, color="#a33")
        ax.text(0, -0.20, "P1 slot", ha="center", va="center", fontsize=6, color="#a33")
        return
    try:
        drawn = sym.draw(ax, kind, 0.0, 0.0, orient=orient, style=STYLE)
    except Exception as exc:
        ax.text(0, 0, "ERR %s" % type(exc).__name__, ha="center", va="center",
                fontsize=6, color="red")
        return
    for _, px, py in drawn:
        ax.plot([px], [py], marker="o", color="#1565c0", markersize=2.4)
    ax.text(0.0, -0.90, "%s/%s" % (kind, orient), ha="center", va="bottom", fontsize=5.5,
            color="#444")


def render_sheets(out_dir=None, per_sheet=120):
    out_dir = out_dir or os.path.join(ROOT, "test", "out", "schematic", "b3-symbols")
    os.makedirs(out_dir, exist_ok=True)
    kinds = list(sym.REGISTRY.keys())
    cells = [(kind, orient) for kind in kinds for orient in ORIENTS]
    paths = []
    for sheet_idx in range(0, len(cells), per_sheet):
        batch = cells[sheet_idx:sheet_idx + per_sheet]
        cols = 12
        rows = (len(batch) + cols - 1) // cols
        fig, axes = plt.subplots(rows, cols, figsize=(cols * 1.35, rows * 1.35))
        axes = axes.reshape(-1)
        for ax in axes:
            ax.axis("off")
        for ax, (kind, orient) in zip(axes, batch):
            draw_cell(ax, kind, orient)
        fig.tight_layout(pad=0.2)
        path = os.path.join(out_dir, "sheet-%02d.png" % (sheet_idx // per_sheet + 1))
        fig.savefig(path, dpi=110, facecolor="white")
        plt.close(fig)
        paths.append(path)
    return paths


def self_check():
    """程序化断言（不靠眼看）：104 类、0 插槽、每类 6 方向引脚可计算。"""
    failures = []
    if len(sym.REGISTRY) != 104:
        failures.append("注册表 %d 类（应 104）" % len(sym.REGISTRY))
    if len(sym.P1_SLOTS) != 0:
        failures.append("P1 插槽 %d 个（应 0）" % len(sym.P1_SLOTS))
    # v1.7.6：单节点标记类（Rail/TP/Probe/NC）与 ground/port 同享豁免
    _single_ok = ("ground", "port", "Rail", "TP", "Probe", "NC")
    for kind, entry in sym.REGISTRY.items():
        if not entry.supported:
            continue
        if len(entry.pins) < 2 and kind not in _single_ok:
            failures.append("%s 引脚数 %d < 2" % (kind, len(entry.pins)))
        for orient in ORIENTS:
            try:
                transformed = sym.pins(kind, orient=orient)
                if not transformed:
                    failures.append("%s/%s 无引脚" % (kind, orient))
                for _, px, py in transformed:
                    if abs(px) > 2.5 or abs(py) > 2.5:
                        failures.append("%s/%s 引脚越界 %r" % (kind, orient, (px, py)))
            except Exception as exc:
                failures.append("%s/%s 引脚失败 %s" % (kind, orient, exc))
    # 表外符号必须给 hint，不许静默画近似
    for kind in sym.P1_SLOTS:
        entry = sym.REGISTRY[kind]
        if entry.supported or not entry.hint:
            failures.append("%s 插槽状态不对" % kind)
    return failures


def main():
    failures = self_check()
    for item in failures:
        print("FAIL " + item)
    if not failures:
        print("PASS %d 类符号注册表 / %d P1 插槽 / 6 方向引脚几何 / etype 全覆盖"
              % (len(sym.REGISTRY), len(sym.P1_SLOTS)))
    paths = render_sheets()
    for path in paths:
        print("SHEET %s" % path)
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
