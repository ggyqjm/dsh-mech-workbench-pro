#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""器件剖面模板通道（B13）：nmos / pmos / pn / npn。

不参与网表预言机；用模板断言（层数、填充、hatch、标注集合、尺寸线数值）验收。
只允许模板化绘制，不做自由绘制。
"""
import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Rectangle  # noqa: E402

INK = "#1a1a1a"
FILL_SUB = "#f2f2f2"
FILL_N = "#b7c9dc"
FILL_P = "#dcc8c8"
FILL_METAL = "#9a9a9a"
FILL_POLY = "#c9c9c9"

# 每种剖面的模板：layers 为 (x0, y0, w, h, fill, hatch, label)
# dims 为 (x1, y1, x2, y2, text, axis)
TEMPLATES = {
    "nmos": {
        "substrate": "P 型衬底",
        "layers": [
            (1.2, 0.8, 4.4, 2.2, FILL_SUB, None, "P 型衬底"),
            (1.9, 2.0, 1.1, 1.0, FILL_N, None, "n⁺"),
            (3.8, 2.0, 1.1, 1.0, FILL_N, None, "n⁺"),
            (3.0, 3.0, 0.8, 0.16, None, "////", "SiO₂"),
            (3.0, 3.16, 0.8, 0.55, FILL_POLY, None, "多晶硅"),
            (2.3, 3.0, 0.18, 0.42, FILL_METAL, None, "S"),
            (4.42, 3.0, 0.18, 0.42, FILL_METAL, None, "D"),
            (3.31, 3.71, 0.18, 0.35, FILL_METAL, None, "G"),
        ],
        "lines": [
            ((3.0, 3.0), (3.8, 3.0), "dashed", "沟道"),
            ((3.31, 4.06), (3.31, 4.55), "solid", "G"),
            ((2.39, 3.42), (2.39, 4.55), "solid", "S"),
            ((4.51, 3.42), (4.51, 4.55), "solid", "D"),
            ((3.85, 3.4), (4.7, 3.4), "solid", "多晶硅"),
            ((5.35, 0.8), (5.35, 0.45), "solid", "B"),
        ],
        "labels": ["S", "G", "D", "B", "n⁺", "p⁻", "SiO₂", "多晶硅", "P 型衬底"],
        "dims": [
            ((3.0, 1.55), (3.8, 1.55), "L", "x"),
            ((2.0, 0.25), (4.9, 0.25), "W", "x"),
        ],
    },
    "pmos": {
        "substrate": "N 型衬底",
        "layers": [
            (1.2, 0.8, 4.4, 2.2, FILL_SUB, None, "N 型衬底"),
            (1.9, 2.0, 1.1, 1.0, FILL_P, None, "p⁺"),
            (3.8, 2.0, 1.1, 1.0, FILL_P, None, "p⁺"),
            (3.0, 3.0, 0.8, 0.16, None, "////", "SiO₂"),
            (3.0, 3.16, 0.8, 0.55, FILL_POLY, None, "多晶硅"),
            (2.3, 3.0, 0.18, 0.42, FILL_METAL, None, "S"),
            (4.42, 3.0, 0.18, 0.42, FILL_METAL, None, "D"),
            (3.31, 3.71, 0.18, 0.35, FILL_METAL, None, "G"),
        ],
        "lines": [
            ((3.0, 3.0), (3.8, 3.0), "dashed", "沟道"),
            ((3.31, 4.06), (3.31, 4.55), "solid", "G"),
            ((2.39, 3.42), (2.39, 4.55), "solid", "S"),
            ((4.51, 3.42), (4.51, 4.55), "solid", "D"),
            ((3.85, 3.4), (4.7, 3.4), "solid", "多晶硅"),
            ((5.35, 0.8), (5.35, 0.45), "solid", "B"),
        ],
        "labels": ["S", "G", "D", "B", "p⁺", "n⁻", "SiO₂", "多晶硅", "N 型衬底"],
        "dims": [
            ((3.0, 1.55), (3.8, 1.55), "L", "x"),
            ((2.0, 0.25), (4.9, 0.25), "W", "x"),
        ],
    },
    "pn": {
        "substrate": "P 区 / N 区",
        "layers": [
            (1.2, 0.8, 2.9, 2.4, FILL_P, None, "P 区"),
            (4.1, 0.8, 2.9, 2.4, FILL_N, None, "N 区"),
            (3.8, 0.8, 0.6, 2.4, None, "\\\\\\\\", "耗尽区"),
        ],
        "lines": [],
        "labels": ["P 区", "N 区", "耗尽区", "x_p", "x_n"],
        "dims": [
            ((2.4, 0.3), (3.8, 0.3), "x_p", "x"),
            ((4.4, 0.3), (6.0, 0.3), "x_n", "x"),
        ],
    },
    "npn": {
        "substrate": "N⁺ / P / N",
        "layers": [
            (1.2, 0.8, 5.6, 2.6, FILL_N, None, "N 集电区"),
            (1.2, 2.4, 1.6, 1.0, FILL_N, None, "N⁺ 发射区"),
            (2.8, 1.8, 0.8, 1.6, FILL_P, None, "P 基区"),
            (3.6, 2.4, 1.6, 1.0, FILL_N, None, "N 集电区"),
            (2.72, 2.4, 0.10, 1.0, None, "////", "发射结耗尽区"),
            (3.58, 2.4, 0.10, 1.0, None, "////", "集电结耗尽区"),
            (2.0, 3.3, 0.18, 0.36, FILL_METAL, None, "E"),
            (2.64, 3.3, 0.18, 0.36, FILL_METAL, None, "B"),
            (4.3, 3.3, 0.18, 0.36, FILL_METAL, None, "C"),
        ],
        "lines": [
            ((2.09, 3.66), (2.09, 4.2), "solid", "E"),
            ((2.73, 3.66), (2.73, 4.2), "solid", "B"),
            ((4.39, 3.66), (4.39, 4.2), "solid", "C"),
        ],
        "labels": ["E", "B", "C", "N⁺ 发射区", "P 基区", "N 集电区", "W", "L"],
        "dims": [
            ((2.8, 0.3), (3.6, 0.3), "L", "x"),
            ((2.1, 1.4), (2.7, 1.4), "W", "x"),
        ],
    },
}


class StructError(Exception):
    def __init__(self, message, code="struct_template"):
        super().__init__(message)
        self.message = message
        self.code = code


def _unit(value):
    text = str(value)
    for suffix in ("um", "u", "μm"):
        if text.endswith(suffix):
            text = text[:-len(suffix)]
            break
    return float(text)


def _setup_fonts(spec):
    """复用 viz_figure 的字体链，保证中文标注不是豆腐块。"""
    try:
        from matplotlib import rcParams
        import figure as _fig
        _fontset, family, _usetex, _notes = _fig.resolve_math_options(spec, matplotlib)
        rcParams["font.family"] = family
        rcParams["font.sans-serif"] = family
        rcParams["axes.unicode_minus"] = False
    except Exception:
        pass


def render_struct(spec):
    out = spec.get("out")
    if not out:
        raise StructError("spec 缺少 out")
    _setup_fonts(spec)
    struct = spec.get("struct") or {}
    kind = str(struct.get("kind") or "").lower()
    if kind not in TEMPLATES:
        raise StructError("未知剖面模板 %r（支持 %s）" % (kind, "、".join(sorted(TEMPLATES))))
    template = TEMPLATES[kind]
    params = struct.get("params") or {}

    fig, ax = plt.subplots(figsize=(3.9, 2.8))
    ax.set_xlim(0.6, 7.6)
    ax.set_ylim(0.02, 4.9)
    ax.set_aspect("equal")
    ax.axis("off")

    for (x, y, w, h, fill, hatch, label) in template["layers"]:
        rect = Rectangle((x, y), w, h, facecolor=fill if fill else "white",
                         edgecolor=INK, linewidth=1.0, hatch=hatch or None)
        ax.add_patch(rect)
    for (p1, p2, style, _name) in template["lines"]:
        ax.plot([p1[0], p2[0]], [p1[1], p2[1]], color=INK, linewidth=1.0,
                linestyle="--" if style == "dashed" else "-")

    # 区域名尽量写在块内；引脚名写在引出线末端
    inner = {"P 型衬底": (1.55, 1.05), "N 型衬底": (1.55, 1.05), "P 区": (2.6, 1.6),
             "N 区": (5.5, 1.6), "耗尽区": (4.1, 3.4), "n⁺": (2.45, 2.35),
             "p⁺": (2.45, 2.35), "SiO₂": (3.4, 2.7), "多晶硅": (5.05, 3.4),
             "N 集电区": (4.9, 1.6), "N⁺ 发射区": (2.0, 2.9), "P 基区": (3.2, 2.6)}
    drawn_labels = []
    for label in template["labels"]:
        if label in inner and label in ("n⁺", "p⁺") and label == "n⁺":
            ax.text(2.45, 2.35, label, ha="center", va="center", fontsize=8, color=INK)
            ax.text(4.35, 2.35, label, ha="center", va="center", fontsize=8, color=INK)
            drawn_labels.append(label)
            continue
        if label in ("S", "G", "D", "B", "E", "C"):
            pos = {"S": (2.39, 4.68), "D": (4.51, 4.68), "G": (3.31, 4.72),
                   "E": (2.09, 4.35), "C": (4.39, 4.35)}.get(label)
            if pos is None:  # B：MOS 在衬底引出，BJT 在基极引出
                pos = (5.35, 0.3) if kind in ("nmos", "pmos") else (2.73, 4.35)
            ax.text(pos[0], pos[1], label, ha="center", va="center", fontsize=8, color=INK)
            drawn_labels.append(label)
            continue
        if label in ("x_p", "x_n", "W", "L"):
            continue
        if label == "p⁻":
            ax.text(1.45, 2.72, label, ha="center", va="center", fontsize=7, color=INK)
            drawn_labels.append(label)
            continue
        if label == "n⁻":
            ax.text(1.45, 2.72, label, ha="center", va="center", fontsize=7, color=INK)
            drawn_labels.append(label)
            continue
        if label in inner:
            ax.text(inner[label][0], inner[label][1], label, ha="center", va="center",
                    fontsize=7.5, color=INK)
            drawn_labels.append(label)

    dims_drawn = {}
    for (p1, p2, name, axis) in template["dims"]:
        if axis == "x":
            ax.annotate("", xy=(p2[0], p2[1]), xytext=(p1[0], p1[1]),
                        arrowprops={"arrowstyle": "<->", "color": INK, "lw": 0.9})
        else:
            ax.annotate("", xy=(p2[0], p2[1]), xytext=(p1[0], p1[1]),
                        arrowprops={"arrowstyle": "<->", "color": INK, "lw": 0.9})
        value = params.get(name)
        text = "%s = %s" % (name, value) if value is not None else name
        ax.text((p1[0] + p2[0]) / 2.0, p1[1] - 0.22, text, ha="center", va="top",
                fontsize=7, color=INK)
        dims_drawn[name] = value

    checks = []
    fills = [layer[4] for layer in template["layers"] if layer[4]]
    hatches = [layer[5] for layer in template["layers"] if layer[5]]
    min_layers, min_fills = {
        "nmos": (7, 4), "pmos": (7, 4), "npn": (5, 4), "pn": (3, 2),
    }[kind]
    checks.append(("剖面层数", len(template["layers"]) >= min_layers,
                   "%d 层（≥%d）" % (len(template["layers"]), min_layers)))
    checks.append(("填充色齐全", len(fills) >= min_fills,
                   "%d 处填充（≥%d）" % (len(fills), min_fills)))
    checks.append(("hatch 存在", len(hatches) >= 1, "%s" % ",".join(hatches)))
    expected = [l for l in template["labels"] if l not in ("W", "L", "x_p", "x_n")]
    missing_labels = [l for l in expected if l not in drawn_labels]
    checks.append(("标注集合", not missing_labels,
                   "缺：%s" % "、".join(missing_labels) if missing_labels
                   else "、".join(expected)))
    checks.append(("尺寸线", len(dims_drawn) >= 2, "、".join(sorted(dims_drawn))))
    missing = [w for w in ("L", "W") if w in [d[2] for d in template["dims"]]
               and params.get(w) is None]
    checks.append(("尺寸数值给定", not missing, "缺：%s" % "、".join(missing) if missing else "齐"))

    out_dir = os.path.dirname(os.path.abspath(out))
    if out_dir and not os.path.isdir(out_dir):
        os.makedirs(out_dir, exist_ok=True)
    svg_path = os.path.splitext(out)[0] + ".svg"
    fig.savefig(out, dpi=600, facecolor="white")
    fig.savefig(svg_path, facecolor="white")
    plt.close(fig)
    from PIL import Image
    with Image.open(out) as image:
        width_px, height_px = image.size

    failed = [c for c in checks if not c[1]]
    return {
        "ok": not failed,
        "kind": "struct:" + kind,
        "checks": [{"name": n, "pass": p, "note": note} for (n, p, note) in checks],
        "data": {"kind": kind, "layers": len(template["layers"]),
                 "labels": template["labels"], "dims": dims_drawn,
                 "params": params},
        "error": None if not failed else "剖面模板断言失败：%s" % "；".join(
            c[0] for c in failed),
        "out": out, "svg": svg_path, "width": width_px, "height": height_px,
    }


def main(argv):
    spec = None
    i = 0
    while i < len(argv):
        if argv[i] == "--spec" and i + 1 < len(argv):
            with open(argv[i + 1], "r", encoding="utf-8") as handle:
                spec = json.load(handle)
            i += 2
        else:
            i += 1
    if spec is None:
        sys.stdout.write(json.dumps({"ok": False, "error": "缺少 --spec"}, ensure_ascii=False))
        return 1
    try:
        result = render_struct(spec)
    except StructError as exc:
        sys.stdout.write(json.dumps({"ok": False, "error": exc.message, "error_code": exc.code},
                                    ensure_ascii=False))
        return 1
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
