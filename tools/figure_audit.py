#!/usr/bin python
# -*- coding: utf-8 -*-
"""figure_audit.py —— 出图外观体检：批量渲染所有图种，量化检查"字压字 / 字贴死"。

为什么要有它
------------
`test/viz_cases.py` 只检查"文件存在、够大、后端对、没警告"，不检查**画出来好不好看**。
于是 `multipanel` 里 ylabel 与刻度数字可以零间隙贴死（渲染成 `M (kN·m)5`）而用例全绿。
本工具在渲染的最后一刻（`Figure.savefig`）拦截整张图，取每个 Text 的像素包围盒，
用几何判据给出两类别：

  overlap  两个文字框相交面积 > 小块面积的 15%（真压字）
  touching 两框在某个方向上间隙 < 1.5 px，另一个方向相交（贴死但没压上）

用法
----
    python tools/figure_audit.py                # 跑内置图种集合，JSON 落盘
    python tools/figure_audit.py --json out.json
    python tools/figure_audit.py --only multipanel
    python tools/figure_audit.py --spec a.json --spec b.json   # 额外指定 spec 文件

输出每个 case 的 `n_texts / overlaps / touching`，并按"最差在前"排序打印。
注意：`bbox_inches="tight"` 会把画面裁到内容边界，所以**不判"超出画布"**（那不会丢字），
只判字与字之间的相对位置。
"""

import argparse
import glob
import json
import os
import sys
import tempfile

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt                       # noqa: E402
from matplotlib.figure import Figure as _Figure        # noqa: E402
from matplotlib.text import Text                       # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "test"))

OVERLAP_RATIO = 0.15   # 相交面积 / 小块面积 的阈值
TOUCH_GAP_PX = 1.5     # 间隙小于这么多像素算"贴死"
MAX_LIST = 12          # 每类最多列多少条，避免刷屏

_records = {}
_current = {"case": "?"}
_orig_savefig = _Figure.savefig


def _box_text(item):
    return item["text"]


def _out_of_range_tick_labels(fig):
    """找出"刻度值落在坐标轴可视范围之外"的刻度标签 artist id。

    matplotlib 会为超出 ylim 的刻度也生成 Text 对象（`get_visible()` 仍是 True），
    真正渲染时它们被 Axis.draw 过滤掉、画不出来；若不剔除，就会把
    "上图的 -6" 与 "下图的 12" 判成压字（实测踩到：ratio 0.96 的假报警）。
    """
    hidden = set()
    for ax in fig.axes:
        # 整轴关掉（axis_off / axison=False）时不该有刻度标签参与度量：
        # 卡诺图、真值表这类"只画图元"的预设正是这种情况（实测假报过 '0.2' 压脚注）。
        if not getattr(ax, "axison", True):
            for label in list(ax.get_xticklabels()) + list(ax.get_yticklabels()):
                hidden.add(id(label))
            continue
        for axis, getter in ((ax.yaxis, ax.get_yticklabels), (ax.xaxis, ax.get_xticklabels)):
            try:
                lo, hi = axis.get_view_interval()
                ticks = list(axis.get_major_ticks())
                labels = list(getter(which="major"))
            except Exception:                                   # noqa: BLE001
                continue
            if len(ticks) != len(labels):
                continue
            for tick, label in zip(ticks, labels):
                try:
                    loc = float(tick.get_loc())
                except Exception:                               # noqa: BLE001
                    continue
                if loc < min(lo, hi) - 1e-12 or loc > max(lo, hi) + 1e-12:
                    hidden.add(id(label))
    return hidden


def inspect_figure(fig):
    """量一张 Figure 里所有文字的包围盒，返回缺陷清单。"""
    # 必须先真画一遍：图例/约束布局/3D 轴标签的位置都是在 draw 阶段才定下来的，
    # 只在 savefig 前测量会读到一堆"还没摆好"的框（实测：所有图例项都报同一个矩形，
    # 于是 '仿真'×'实测' 假报 ratio=1.00）。这一步很关键，不是保险。
    try:
        fig.canvas.draw()
    except Exception:                                           # noqa: BLE001
        pass
    try:
        renderer = fig.canvas.get_renderer()
    except Exception:
        fig.canvas.draw()
        renderer = fig.canvas.get_renderer()

    items = []
    hidden = _out_of_range_tick_labels(fig)
    for artist in fig.findobj(Text):
        if id(artist) in hidden:
            continue
        if not artist.get_visible():
            continue
        text = (artist.get_text() or "").strip()
        if not text:
            continue
        try:
            box = artist.get_window_extent(renderer)
        except Exception:
            continue
        if box.width <= 0 or box.height <= 0:
            continue
        items.append({
            "text": text.replace("\n", "⏎")[:48],
            "box": box,
            "size": float(artist.get_fontsize() or 0),
        })

    overlaps = []
    touching = []
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            a, b = items[i]["box"], items[j]["box"]
            inter_x = min(a.x1, b.x1) - max(a.x0, b.x0)
            inter_y = min(a.y1, b.y1) - max(a.y0, b.y0)
            if inter_x > 0 and inter_y > 0:
                area = inter_x * inter_y
                small = min(a.width * a.height, b.width * b.height) or 1.0
                ratio = area / small
                if ratio > OVERLAP_RATIO:
                    overlaps.append({
                        "a": _box_text(items[i]),
                        "b": _box_text(items[j]),
                        "ratio": round(ratio, 3),
                    })
                continue
            gap_x = max(a.x0 - b.x1, b.x0 - a.x1)
            gap_y = max(a.y0 - b.y1, b.y0 - a.y1)
            # 一个方向相交、另一个方向只差一点点 —— 视觉上就是贴在一起
            if gap_x <= 0 and 0 <= gap_y < TOUCH_GAP_PX:
                touching.append({
                    "a": _box_text(items[i]), "b": _box_text(items[j]),
                    "gap_px": round(gap_y, 2), "dir": "vertical",
                })
            elif gap_y <= 0 and 0 <= gap_x < TOUCH_GAP_PX:
                touching.append({
                    "a": _box_text(items[i]), "b": _box_text(items[j]),
                    "gap_px": round(gap_x, 2), "dir": "horizontal",
                })

    overlaps.sort(key=lambda r: -r["ratio"])
    touching.sort(key=lambda r: r["gap_px"])
    return {
        "n_texts": len(items),
        "overlaps": overlaps[:MAX_LIST],
        "n_overlaps": len(overlaps),
        "touching": touching[:MAX_LIST],
        "n_touching": len(touching),
    }


def _patched_savefig(self, fname, *args, **kwargs):
    case = _current["case"]
    try:
        _records[case] = inspect_figure(self)
    except Exception as exc:                                    # noqa: BLE001
        _records[case] = {"error": "%s: %s" % (type(exc).__name__, exc)}
    return _orig_savefig(self, fname, *args, **kwargs)


_Figure.savefig = _patched_savefig


# 每个 preset 一份**最小但合法**的示例输入。学科预设是"学生真的会要"的图种，
# 不覆盖它们就等于没体检（只测了通用折线柱状图）。
PRESET_EXAMPLES = {
    "axial": {"preset": "axial", "unit": "kN",
              "points": [{"x": 0, "value": 0}, {"x": 2, "value": 10}, {"x": 4, "value": 0}]},
    "shear": {"preset": "shear", "unit": "kN",
              "points": [{"x": 0, "value": 5}, {"x": 2, "value": -5}, {"x": 4, "value": 5}]},
    "moment": {"preset": "moment", "unit": "kN·m",
               "points": [{"x": 0, "value": 0}, {"x": 2, "value": 10}, {"x": 4, "value": 0}]},
    "torque": {"preset": "torque", "unit": "kN·m",
               "points": [{"x": 0, "value": 0}, {"x": 1, "value": 3}, {"x": 2, "value": 3}]},
    "deflection": {"preset": "deflection", "unit": "mm",
                   "points": [{"x": 0, "value": 0}, {"x": 2, "value": -1.2}, {"x": 4, "value": 0}]},
    "stress": {"preset": "stress", "unit": "MPa", "type": "linear",
               "dist": [{"y": -60, "sigma": -40}, {"y": 0, "sigma": 0}, {"y": 60, "sigma": 40}]},
    "mohr": {"preset": "mohr", "sigma_x": 50, "sigma_y": -20, "tau_xy": 30, "unit": "MPa"},
    "bode": {"preset": "bode", "num": [1], "den": [1, 1000]},
    "truth_table": {"preset": "truth_table", "inputs": ["A", "B"],
                    "outputs": [{"name": "Y", "rows": ["0", "1", "1", "1"]}]},
    "kmap": {"preset": "kmap", "vars": ["A", "B"], "minterms": [1, 2, 3]},
    "spectrum": {"preset": "spectrum", "freqs": [1000, 2000, 3000, 4000],
                 "mags": [1.0, 0.5, 0.25, 0.1]},
    "polezero": {"preset": "polezero", "poles": [[-1000, 0], [-2000, 0]], "zeros": [[0, 0]]},
    "smith": {"preset": "smith", "points": [[1.0, 0.0], [2.0, 1.0], [0.5, -0.5]]},
    "timing": {"preset": "timing", "step": 1.0,
               "signals": [{"name": "CLK", "waves": "01010101"},
                           {"name": "D", "waves": "00110011"},
                           {"name": "Q", "waves": "00111100"}]},
    "bjt_output": {"preset": "bjt_output",
                   "curves": [{"label": "Ib=10µA", "x": [0, 1, 2], "y": [0, 1.1, 2.2]},
                              {"label": "Ib=20µA", "x": [0, 1, 2], "y": [0, 2.0, 4.0]}]},
    "mos_output": {"preset": "mos_output",
                   "curves": [{"label": "Vgs=2V", "x": [0, 1, 2, 3], "y": [0, 0.9, 1.8, 2.6]},
                              {"label": "Vgs=3V", "x": [0, 1, 2, 3], "y": [0, 1.7, 3.3, 4.6]}]},
    "mos_transfer": {"preset": "mos_transfer",
                     "curves": [{"label": "Vds=5V", "x": [0, 1, 2, 3], "y": [0, 0.2, 1.0, 2.4]}]},
    "diode_iv": {"preset": "diode_iv",
                 "curves": [{"label": "1N4148", "x": [0, 0.4, 0.6, 0.7],
                             "y": [0, 0.001, 0.05, 0.4]}]},
    "constellation": {"preset": "constellation", "scheme": "qpsk", "label_bits": True},
    "eye": {"preset": "eye", "bits": [0, 1, 1, 0, 1, 0, 0, 1], "sps": 8},
    "ber_curve": {"preset": "ber_curve", "eb_n0_db": [0, 2, 4, 6, 8],
                  "pe": [0.0786, 0.0375, 0.0125, 0.0024, 0.00019]},
}


def _translate_kinds(node):
    """把面板里的旧写法 `kind` 翻成 `preset`（与 index.js 的 translateDiagramKeys 同口径）。

    不做这一步，`test/cases/diagram_*.json` 喂进 figure.py 只会画出一个空坐标系
    （引擎不认识 kind=shear，因为预设是显式 `preset` 才展开的）—— 实测踩到过。
    """
    if isinstance(node, dict):
        kind = node.get("kind")
        if isinstance(kind, str) and kind in PRESET_EXAMPLES and not node.get("preset"):
            node["preset"] = kind
        for value in node.values():
            _translate_kinds(value)
    elif isinstance(node, list):
        for item in node:
            _translate_kinds(item)
    return node


def collect_specs():
    """内置图种集合：viz_cases 用例 + diagram_*.json + 全部学科 preset。"""
    specs = {}
    try:
        import viz_cases
        for name, spec in viz_cases.cases().items():
            specs["viz:" + name] = spec
    except Exception as exc:                                    # noqa: BLE001
        sys.stderr.write("[warn] 无法导入 viz_cases：%s\n" % exc)
    for path in sorted(glob.glob(os.path.join(ROOT, "test", "cases", "diagram_*.json"))):
        try:
            with open(path, "r", encoding="utf-8") as handle:
                spec = json.load(handle)
        except Exception as exc:                                # noqa: BLE001
            sys.stderr.write("[warn] 读不了 %s：%s\n" % (path, exc))
            continue
        specs["diagram:" + os.path.basename(path)[: -5]] = _translate_kinds(spec)
    for name, spec in PRESET_EXAMPLES.items():
        specs["preset:" + name] = dict(spec)
    return specs


def measure_image(path):
    """从成品 PNG 反量"画布利用"：内容包围盒占画布的比例，以及四边留白。

    文字度量只能抓到"字压字"，抓不到"整张图偏到一边 / 上下各空 40%" 这种构图病
    （卡诺图、真值表、Smith 圆图实测都是这个毛病）。这一项专门补那个盲区。
    """
    try:
        from PIL import Image
    except Exception:                                           # noqa: BLE001
        return {}
    try:
        with Image.open(path) as img:
            rgb = img.convert("RGB")
            width, height = rgb.size
            small = rgb.resize((min(width, 320), max(1, int(height * min(width, 320) / width))))
            pixels = small.load()
            w, h = small.size
            x0, y0, x1, y1 = w, h, -1, -1
            for y in range(h):
                for x in range(w):
                    r, g, b = pixels[x, y]
                    if r < 250 or g < 250 or b < 250:
                        if x < x0:
                            x0 = x
                        if x > x1:
                            x1 = x
                        if y < y0:
                            y0 = y
                        if y > y1:
                            y1 = y
    except Exception:                                           # noqa: BLE001
        return {}
    if x1 < 0:
        return {"fill": 0.0}
    box_w = (x1 - x0 + 1) / float(w)
    box_h = (y1 - y0 + 1) / float(h)

    # 只看"正文区域"：裁掉顶部标题带与底部脚注带，否则一条脚注就把包围盒拉到画布两端，
    # 掩盖掉"内容挤在右边 / 上下各空一半"这类构图病（卡诺图、真值表就是这样骗过了 fill）。
    band_top, band_bottom = int(h * 0.06), int(h * 0.88)
    bx0, by0, bx1, by1 = w, h, -1, -1
    ink_sum = 0
    cx_sum = cy_sum = 0.0
    for y in range(band_top, max(band_top + 1, band_bottom)):
        for x in range(w):
            r, g, b = pixels[x, y]
            if r < 250 or g < 250 or b < 250:
                ink_sum += 1
                cx_sum += x
                cy_sum += y
                if x < bx0:
                    bx0 = x
                if x > bx1:
                    bx1 = x
                if y < by0:
                    by0 = y
                if y > by1:
                    by1 = y
    if bx1 < 0:
        return {"fill": round(box_w * box_h, 3)}
    span_w = (bx1 - bx0 + 1) / float(w)
    span_h = (by1 - by0 + 1) / float(h)
    return {
        "fill": round(box_w * box_h, 3),
        "span_w": round(span_w, 3),
        "span_h": round(span_h, 3),
        "cx": round(cx_sum / ink_sum / w, 3),
        "cy": round(cy_sum / ink_sum / float(h), 3),
        "ink": round(ink_sum / float(max(1, (band_bottom - band_top) * w)), 3),
        "margin_l": round(bx0 / float(w), 3),
        "margin_r": round((w - 1 - bx1) / float(w), 3),
    }


def run_one(name, spec, out_dir):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    import figure as figure_mod

    raw = dict(spec)
    raw.pop("expect_error", None)
    raw["out"] = os.path.join(out_dir, name.replace(":", "_").replace("/", "_") + ".png")
    if "title" not in raw:
        raw["title"] = name
    _current["case"] = name
    record = {"case": name}
    try:
        payload = figure_mod.render(raw)
        record["ok"] = bool(payload.get("ok", True))
        record["backend"] = payload.get("backend")
        record["kinds"] = payload.get("kinds")
        record["size"] = "%sx%s" % (payload.get("width"), payload.get("height"))
    except Exception as exc:                                    # noqa: BLE001
        record["ok"] = False
        record["error"] = "%s: %s" % (type(exc).__name__, exc)
    stats = _records.get(name)
    if stats is None:
        record.setdefault("note", "没有捕获到 savefig（可能走了 pillow 后端）")
    else:
        record.update(stats)
    if os.path.exists(raw["out"]):
        record.update(measure_image(raw["out"]))
    return record


def main(argv):
    parser = argparse.ArgumentParser(description="出图外观体检")
    parser.add_argument("--json", default=os.path.join(ROOT, "test", "out", "figure-audit.json"))
    parser.add_argument("--only", default=None, help="只跑名字包含该子串的 case")
    parser.add_argument("--spec", action="append", default=[], help="额外 spec 文件，可重复")
    parser.add_argument("--out-dir", default=os.path.join(ROOT, "test", "out", "figure-audit"))
    args = parser.parse_args(argv)

    os.makedirs(args.out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(args.json), exist_ok=True)
    specs = collect_specs()
    for path in args.spec:
        with open(path, "r", encoding="utf-8") as handle:
            specs["spec:" + os.path.basename(path)] = json.load(handle)
    if args.only:
        specs = {k: v for k, v in specs.items() if args.only in k}
    if not specs:
        sys.stderr.write("没有可跑的 case\n")
        return 2

    records = []
    for name in sorted(specs):
        records.append(run_one(name, specs[name], args.out_dir))
        plt.close("all")

    records.sort(key=lambda r: (-(r.get("n_overlaps") or 0), -(r.get("n_touching") or 0), r["case"]))
    with open(args.json, "w", encoding="utf-8") as handle:
        json.dump({"cases": records}, handle, ensure_ascii=False, indent=2)

    # 计数口径：压字/贴死/渲染失败都算 issue（打印行早已把渲染失败标 BAD，
    # 计数此前漏了它——viz:bad_kind 这类负例就该体现在 with_issues 里）。阈值不动。
    bad = [r for r in records
           if r.get("n_overlaps") or r.get("n_touching") or not r.get("ok", True)]
    print("=" * 78)
    print("figures=%d  clean=%d  with_issues=%d" % (len(records), len(records) - len(bad), len(bad)))
    print("=" * 78)
    for rec in records:
        flags = []
        if rec.get("n_overlaps"):
            flags.append("压字×%d" % rec["n_overlaps"])
        if rec.get("n_touching"):
            flags.append("贴死×%d" % rec["n_touching"])
        if not rec.get("ok", True):
            flags.append("渲染失败")
        fill = rec.get("fill")
        fill_note = ""
        if isinstance(fill, (int, float)):
            fill_note = "fill=%.2f" % fill
            span_w, span_h = rec.get("span_w"), rec.get("span_h")
            if isinstance(span_w, (int, float)) and span_w < 0.40:
                flags.append("横向只占%.0f%%" % (span_w * 100))
            if isinstance(span_h, (int, float)) and span_h < 0.40:
                flags.append("纵向只占%.0f%%" % (span_h * 100))
            cx = rec.get("cx")
            if isinstance(cx, (int, float)) and abs(cx - 0.5) > 0.13:
                flags.append("重心偏%s(%.2f)" % ("右" if cx > 0.5 else "左", cx))
        print("%s %-28s texts=%-4s %-9s %s" % ("OK  " if not flags else "BAD ", rec["case"],
                                               rec.get("n_texts", "-"), fill_note, " ".join(flags)))
        for item in rec.get("overlaps", [])[:4]:
            print("      压字 %r × %r  ratio=%.2f" % (item["a"], item["b"], item["ratio"]))
        for item in rec.get("touching", [])[:4]:
            print("      贴死 %r × %r  gap=%.2fpx (%s)" % (item["a"], item["b"], item["gap_px"], item["dir"]))
        if rec.get("error"):
            print("      error: %s" % rec["error"])
    print("-" * 78)
    print("明细已落盘：%s" % args.json)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))