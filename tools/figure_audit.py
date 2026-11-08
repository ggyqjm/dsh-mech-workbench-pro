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

输出每个 case 的 `n_texts / overlaps / touching / n_on_line / n_touch_line / n_clipped`，
并按"最差在前"排序打印。

B22 判据（字 × 字）对全部文字生效；B23 新判据只判**作者放的标注**（series 的 text /
annotate），刻度、轴名、标题、图例、脚注、axes 分数坐标的说明文字属于版式 chrome，
不参与 N1/N2 门禁——它们本来就贴着参考线/画布边排，拿它们当缺陷会把每张图都判红。
为便于核对，JSON 里另存 `n_on_line_all / n_touch_line_all / n_clipped_all`（含 chrome）。

N2 的"画布边"取 **figure 名义画布**（`fig.bbox`），不是 `bbox_inches="tight"` 之后的输出边：
tight 输出四周恒有 `savefig.pad_inches`（0.1 inch ≈ 0.78%~1.2% 画宽）的强制留白，
任何"紧贴输出边"的度量都会把定义该边的文字判红，等于永远量不准。被裁的真实含义是
**文字伸出名义画布**（非 tight 导出时就会被切掉），所以判"伸出量 > 1% 画布尺寸"。
"""

import argparse
import glob
import json
import math
import os
import sys
import tempfile

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt                       # noqa: E402
from matplotlib.figure import Figure as _Figure        # noqa: E402
from matplotlib.text import Text                       # noqa: E402
from matplotlib.transforms import Bbox                 # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "test"))

OVERLAP_RATIO = 0.15   # 相交面积 / 小块面积 的阈值
TOUCH_GAP_PX = 1.5     # 间隙小于这么多像素算"贴死"
MAX_LIST = 12          # 每类最多列多少条，避免刷屏

# --- B23 新判据（阈值先写死，量完不许回头改） --------------------------------
# N1 label-on-line：文字 bbox 被线/填充边界穿过，或净距过小
ON_LINE_RATIO = 0.03   # 被线穿过的面积 / 文字 bbox 面积
ON_LINE_GAP_PX = 2.0   # 不相交但净距小于这么多像素 → 贴线
# N2 text-clipped：文字伸出名义画布的幅度超过画布尺寸的 1%（见模块 docstring）
CLIP_MARGIN = 0.01
# 单字符标记字形：零极点图里 ○/× 画在数据点上，本质是 marker 而不是作者标注
MARKER_GLYPHS = {"○", "●", "×", "✕", "□", "■", "△", "▲", "◇", "◆", "☆", "★"}
# 原理图由 zcode 车道维护（B23 红线：不许动 scripts/schematic*），它的 B23 判据不门禁
B23_EXEMPT_CASES = ("viz:schematic",)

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


# --------------------------------------------------------------------------
# B23 N1：文字 × 线 / 填充边界（"压在线上"在 B22 之前完全没有判据）
# --------------------------------------------------------------------------
def _step_vertices(xs, ys):
    """把 steps 型 Line2D 的数据点展开成折线顶点（含垂直跳变段）。

    `Line2D.get_path()` 只存原始折线，drawstyle 在 draw 阶段才应用；
    轴向图的跳变竖线正是靠 steps 画出来的，不展开就会漏判。
    """
    if len(xs) < 2:
        return list(zip(xs, ys))
    verts = [(xs[0], ys[0])]
    for i in range(1, len(xs)):
        verts.append((xs[i], ys[i - 1]))
        verts.append((xs[i], ys[i]))
    return verts


def _line_data_vertices(line):
    xs, ys = line.get_data()
    try:
        style = (line.get_drawstyle() or "").lower()
    except Exception:                                           # noqa: BLE001
        style = ""
    if style.startswith("steps"):
        return _step_vertices(list(xs), list(ys))
    if hasattr(line.get_path(), "vertices"):
        return [(float(p[0]), float(p[1])) for p in line.get_path().vertices]
    return list(zip(xs, ys))


def _axis_grid_ids(fig):
    ids = set()
    for ax in fig.axes:
        try:
            for line in list(ax.get_xgridlines()) + list(ax.get_ygridlines()):
                ids.add(id(line))
        except Exception:                                       # noqa: BLE001
            continue
    return ids


def _skip_patch_ids(fig):
    """不该参与 N1 的 Patch：轴背景、四边框、图例框、文字白底、标注引线。

    这些都是"容器/装饰"，不是数据线；若不排除，每条带白底的标注都会与自己的
    bbox patch 100% 相交，引线又天然贴着自己的文字，整张图全是假报警。
    """
    ids = set()
    for ax in fig.axes:
        try:
            ids.add(id(ax.patch))
        except Exception:                                       # noqa: BLE001
            pass
        try:
            for spine in ax.spines.values():
                ids.add(id(spine))
        except Exception:                                       # noqa: BLE001
            pass
        try:
            legend = ax.get_legend()
            if legend is not None:
                frame = getattr(legend, "legendPatch", None)
                if frame is not None:
                    ids.add(id(frame))
        except Exception:                                       # noqa: BLE001
            pass
        for child in ax.get_children():
            arrow = getattr(child, "arrow_patch", None)
            if arrow is not None:
                ids.add(id(arrow))
    for artist in fig.findobj(Text):
        try:
            patch = artist.get_bbox_patch()
        except Exception:                                       # noqa: BLE001
            patch = None
        if patch is not None:
            ids.add(id(patch))
    return ids


def _collect_barriers(fig):
    """收集参与 N1 的线段：[(x0, y0, x1, y1, 线宽px, 来源名)]。"""
    barriers = []
    grid_ids = _axis_grid_ids(fig)
    skip_ids = _skip_patch_ids(fig)
    pt_to_px = float(fig.dpi) / 72.0

    def add_polyline(verts, transform, thick, name):
        if not verts:
            return
        try:
            pts = transform.transform(verts)
        except Exception:                                       # noqa: BLE001
            return
        for a, b in zip(pts, pts[1:]):
            ax_, ay_ = float(a[0]), float(a[1])
            bx_, by_ = float(b[0]), float(b[1])
            if not all(math.isfinite(v) for v in (ax_, ay_, bx_, by_)):
                continue
            if abs(ax_) > 1e5 or abs(ay_) > 1e5 or abs(bx_) > 1e5 or abs(by_) > 1e5:
                continue
            barriers.append((ax_, ay_, bx_, by_, thick, name))

    for ax in fig.axes:
        for line in ax.get_lines():
            if id(line) in grid_ids or not line.get_visible():
                continue
            try:
                thick = max(1.0, float(line.get_linewidth()) * pt_to_px)
            except Exception:                                   # noqa: BLE001
                thick = 1.0
            name = "line:%s" % (line.get_label() or "?")
            add_polyline(_line_data_vertices(line), line.get_transform(), thick, name)
        for patch in list(getattr(ax, "patches", [])):
            if id(patch) in skip_ids or not patch.get_visible():
                continue
            try:
                thick = max(1.0, float(patch.get_linewidth() or 0) * pt_to_px)
            except Exception:                                   # noqa: BLE001
                thick = 1.0
            name = "patch:%s" % type(patch).__name__
            try:
                verts = [(float(p[0]), float(p[1])) for p in patch.get_path().vertices]
            except Exception:                                   # noqa: BLE001
                continue
            add_polyline(verts, patch.get_transform(), thick, name)
    return barriers


def _clip_length_in_box(x0, y0, x1, y1, box):
    """Liang-Barsky 裁剪：线段落在 box 内的长度（0 = 不相交）。"""
    dx, dy = x1 - x0, y1 - y0
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, x0 - box.x0), (dx, box.x1 - x0),
                 (-dy, y0 - box.y0), (dy, box.y1 - y0)):
        if abs(p) < 1e-12:
            if q < 0:
                return 0.0
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return 0.0
            if r > t0:
                t0 = r
        else:
            if r < t0:
                return 0.0
            if r < t1:
                t1 = r
    if t1 <= t0:
        return 0.0
    return math.hypot(dx, dy) * (t1 - t0)


def _point_box_gap(px, py, box):
    gx = max(box.x0 - px, 0.0, px - box.x1)
    gy = max(box.y0 - py, 0.0, py - box.y1)
    return math.hypot(gx, gy)


def _seg_box_gap(x0, y0, x1, y1, box):
    length = math.hypot(x1 - x0, y1 - y0)
    best = min(_point_box_gap(x0, y0, box), _point_box_gap(x1, y1, box))
    if best - length > ON_LINE_GAP_PX + 1.0:
        return best                       # 整段都不可能进入阈值，直接剪枝
    steps = max(2, int(length // 1.5) + 1)
    for i in range(1, steps):
        t = i / float(steps)
        gap = _point_box_gap(x0 + (x1 - x0) * t, y0 + (y1 - y0) * t, box)
        if gap < best:
            best = gap
            if best <= 0.0:
                break
    return best


def _text_vs_barriers(items, barriers):
    """N1：文字 bbox 与线/填充边界求交（>3%）或净距 <2px。"""
    on_line, touching = [], []
    for item in items:
        box = item["box"]
        area = max(1.0, box.width * box.height)
        hit, near = {}, None
        for x0, y0, x1, y1, thick, name in barriers:
            length = _clip_length_in_box(x0, y0, x1, y1, box)
            if length > 0:
                cur = hit.get(name)
                if cur is None or length > cur[0]:
                    hit[name] = (length, thick)
                continue
            gap = _seg_box_gap(x0, y0, x1, y1, box)
            if gap < ON_LINE_GAP_PX and (near is None or gap < near[1]):
                near = (name, gap)
        for name, (length, thick) in hit.items():
            ratio = (length * thick) / area
            if ratio > ON_LINE_RATIO:
                on_line.append({"text": _box_text(item), "target": name,
                                "ratio": round(ratio, 3)})
        if hit:
            continue                      # 已经"压线"，不再重复记"贴线"
        if near is not None:
            touching.append({"text": _box_text(item), "target": near[0],
                             "gap_px": round(near[1], 2)})
    on_line.sort(key=lambda r: -r["ratio"])
    touching.sort(key=lambda r: r["gap_px"])
    return {
        "n_on_line": len(on_line),
        "on_line": on_line[:MAX_LIST],
        "n_touch_line": len(touching),
        "touch_line": touching[:MAX_LIST],
    }


# --------------------------------------------------------------------------
# B23 N2：文字伸出名义画布（tight 之后输出边恒有 pad，不能当基准）
# --------------------------------------------------------------------------
def _canvas_edge_box(fig, renderer):
    """名义画布（`fig.bbox`，像素），不是 tight 之后的输出边（见模块 docstring）。"""
    try:
        return Bbox.from_extents(0.0, 0.0, float(fig.bbox.width), float(fig.bbox.height))
    except Exception:                              # noqa: BLE001
        return None


def _text_clip(items, canvas):
    """文字伸出名义画布的幅度 > CLIP_MARGIN（按画布尺寸计）→ 命中。"""
    if canvas is None or canvas.width <= 0 or canvas.height <= 0:
        return {"n_clipped": 0, "clipped": []}
    w, h = float(canvas.width), float(canvas.height)
    clipped = []
    for item in items:
        box = item["box"]
        over = {
            "left": max(0.0, canvas.x0 - box.x0) / w,
            "right": max(0.0, box.x1 - canvas.x1) / w,
            "bottom": max(0.0, canvas.y0 - box.y0) / h,
            "top": max(0.0, box.y1 - canvas.y1) / h,
        }
        side, amount = max(over.items(), key=lambda kv: kv[1])
        if amount > CLIP_MARGIN:
            clipped.append({"text": _box_text(item), "side": side,
                            "overhang": round(amount, 4)})
    clipped.sort(key=lambda r: -r["overhang"])
    return {"n_clipped": len(clipped), "clipped": clipped[:MAX_LIST]}


def _chrome_ids(fig, texts):
    """版式 chrome 的文字 artist id：刻度/轴名/标题/图例/脚注/axes 分数坐标说明。

    B23 的 N1/N2 只判"作者相对数据放的标注"。chrome 天然贴着参考线与画布边排
    （刻度数字落在零线上、轴名贴着左缘），把它们算进缺陷会让 35 张图全红。
    """
    ids = set()
    for artist in fig.texts:
        ids.add(id(artist))
    # 3D 轴刻度文字在 mpl 里不挂 axes（`.axes=None`），且投影后的窗口包围盒不可靠；
    # 归为 chrome，3D 图不参与 N1/N2（实测 surface3d 的外向偏移 334% 全是这类幽灵刻度）
    for artist in texts:
        if getattr(artist, "axes", None) is None:
            ids.add(id(artist))
    for ax in fig.axes:
        groups = []
        try:
            groups.append(list(ax.get_xticklabels(which="both")))
            groups.append(list(ax.get_yticklabels(which="both")))
        except Exception:                                       # noqa: BLE001
            pass
        for attribute in ("xaxis", "yaxis"):
            try:
                axis = getattr(ax, attribute)
                groups.append([axis.label, getattr(axis, "_offset_text", None)])
            except Exception:                                   # noqa: BLE001
                pass
        for attribute in ("title", "_left_title", "_right_title"):
            try:
                groups.append([getattr(ax, attribute, None)])
            except Exception:                                   # noqa: BLE001
                pass
        try:
            legend = ax.get_legend()
            if legend is not None:
                groups.append(list(legend.get_texts()))
                groups.append([legend.get_title()])
        except Exception:                                       # noqa: BLE001
            pass
        for group in groups:
            for artist in group:
                if isinstance(artist, Text):
                    ids.add(id(artist))
        # axes 分数坐标里的说明文字（"正方向"、单位提示）也是版式元素
        try:
            axes_trans = ax.transAxes
        except Exception:                                       # noqa: BLE001
            axes_trans = None
        if axes_trans is not None:
            for artist in texts:
                try:
                    if artist.get_transform() is axes_trans:
                        ids.add(id(artist))
                except Exception:                               # noqa: BLE001
                    pass
        # 3D 投影的文字窗口包围盒不可靠（实测外向偏移 334%），整轴退出 B23 判定
        if getattr(ax, "name", "") == "3d" or hasattr(ax, "zaxis"):
            for artist in texts:
                if getattr(artist, "axes", None) is ax:
                    ids.add(id(artist))
    return ids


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
    artists = list(fig.findobj(Text))
    chrome = _chrome_ids(fig, artists)
    for artist in artists:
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
        role = "chrome" if id(artist) in chrome else "label"
        if text in MARKER_GLYPHS:
            role = "marker"
        items.append({
            "text": text.replace("\n", "⏎")[:48],
            "box": box,
            "size": float(artist.get_fontsize() or 0),
            "role": role,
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
    result = {
        "n_texts": len(items),
        "overlaps": overlaps[:MAX_LIST],
        "n_overlaps": len(overlaps),
        "touching": touching[:MAX_LIST],
        "n_touching": len(touching),
    }
    label_items = [item for item in items if item["role"] == "label"]
    if _current.get("case") in B23_EXEMPT_CASES:
        # 原理图车道红线：B23 不判它的标注（B22 的字×字判据照旧保留）
        result.update({"n_on_line": 0, "on_line": [], "n_touch_line": 0, "touch_line": [],
                       "n_clipped": 0, "clipped": [],
                       "n_on_line_all": 0, "n_touch_line_all": 0, "n_clipped_all": 0,
                       "b23_exempt": "schematic 车道（红线：不许动 scripts/schematic*）"})
        return result
    # B23：两条新判据各自兜底——任何一条自身抛异常都不能把整张图的旧度量一起吞掉。
    try:
        barriers = _collect_barriers(fig)
        all_res = _text_vs_barriers(items, barriers)
        judged = _text_vs_barriers(label_items, barriers)
        judged["n_on_line_all"] = all_res["n_on_line"]
        judged["n_touch_line_all"] = all_res["n_touch_line"]
        result.update(judged)
    except Exception as exc:                                    # noqa: BLE001
        result.update({"n_on_line": 0, "on_line": [],
                       "n_touch_line": 0, "touch_line": [],
                       "n_on_line_all": 0, "n_touch_line_all": 0,
                       "line_measure_error": "%s: %s" % (type(exc).__name__, exc)})
    try:
        canvas = _canvas_edge_box(fig, renderer)
        judged = _text_clip(label_items, canvas)
        judged["n_clipped_all"] = _text_clip(items, canvas)["n_clipped"]
        result.update(judged)
    except Exception as exc:                                    # noqa: BLE001
        result.update({"n_clipped": 0, "clipped": [], "n_clipped_all": 0,
                       "clip_measure_error": "%s: %s" % (type(exc).__name__, exc)})
    return result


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

    # 计数口径：压字/贴死/贴线/伸出画布/渲染失败都算 issue（阈值不动）。
    bad = [r for r in records
           if r.get("n_overlaps") or r.get("n_touching")
           or r.get("n_on_line") or r.get("n_touch_line") or r.get("n_clipped")
           or not r.get("ok", True)]
    print("=" * 78)
    print("figures=%d  clean=%d  with_issues=%d" % (len(records), len(records) - len(bad), len(bad)))
    print("=" * 78)
    for rec in records:
        flags = []
        if rec.get("n_overlaps"):
            flags.append("压字×%d" % rec["n_overlaps"])
        if rec.get("n_touching"):
            flags.append("贴死×%d" % rec["n_touching"])
        if rec.get("n_on_line"):
            flags.append("贴线×%d" % rec["n_on_line"])
        if rec.get("n_touch_line"):
            flags.append("近线×%d" % rec["n_touch_line"])
        if rec.get("n_clipped"):
            flags.append("伸出画布×%d" % rec["n_clipped"])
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
        for item in rec.get("on_line", [])[:4]:
            print("      贴线 %r → %s  ratio=%.2f" % (item["text"], item["target"], item["ratio"]))
        for item in rec.get("touch_line", [])[:4]:
            print("      近线 %r → %s  gap=%.2fpx" % (item["text"], item["target"], item["gap_px"]))
        for item in rec.get("clipped", [])[:4]:
            print("      伸出 %r  %s %.2f%%" % (item["text"], item["side"], item["overhang"] * 100))
        if rec.get("error"):
            print("      error: %s" % rec["error"])
    print("-" * 78)
    print("明细已落盘：%s" % args.json)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))