#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""学科预设（preset）：把「学科习惯的数据形状」展开成**通用图元系列**。

架构约定（这是本文件存在的唯一理由）
-----------------------------------
引擎 `figure.py` 只认「坐标系 + 通用系列（line/step/area/scatter/polygon/circle/text/annotate…）」，
**不认识任何学科**。学科的"样子"——工程力学的阶梯内力图、应力分布图、等比例莫尔圆——
全部落在这里：每个预设只是一个**纯函数**，输入该学科的紧凑数据（segments / dist / sigma_x…），
输出一个标准 figure spec（axes + series + 标注）。

因此：
* 想加一种**图型**（新系列种类）→ 改 `figure.py` 的 `SERIES_KINDS`，不要动本文件；
* 想加一种**学科外观**（新预设）→ 在 `PRESETS` 里注册一个展开函数，不要写新的渲染脚本。

本文件不 import 渲染层，也不画图，只做数据 → spec 的展开，因此可以单独测试。
所有预设都会避免两类视觉缺陷：**标注压住图形元素**、**同类信息重复标注**。
"""

import math
import cmath

# 正负配色与既有工程图习惯一致（正蓝负橙），颜色不是唯一信息通道：数值同时标注在图上
COL_POS = "#1c60be"
COL_NEG = "#c4710c"
COL_CURVE = "#1c60be"
COL_AXIS = "#2b3440"
COL_MUTED = "#6c7888"
COL_MARK = "#c62828"
# 卡诺图分组配色（半透明叠加时也要能互相区分）
GROUP_COLORS = ["#2f6fbf", "#e0603c", "#3f9a5a", "#9b59b6", "#d4a017", "#16a2b8", "#c0392b", "#8c564b"]

KIND_TITLES = {
    "axial": "轴力图 N",
    "shear": "剪力图 Q",
    "moment": "弯矩图 M",
    "torque": "扭矩图 T",
    "stress": "横截面正应力分布 σ",
    "mohr": "莫尔应力圆",
    "deflection": "挠曲线 v(x)",
    "bode": "Bode 图 H(jω)",
    "truth_table": "真值表",
    "kmap": "卡诺图",
    "spectrum": "频谱（幅值 dB）",
    "polezero": "零极点图（s 平面 / z 平面单位圆）",
    "smith": "Smith 圆图",
    "timing": "数字时序波形",
}

KIND_SYMBOLS = {
    "axial": ("N", "kN"),
    "shear": ("Q", "kN"),
    "moment": ("M", "kN·m"),
    "torque": ("T", "kN·m"),
    "deflection": ("v", "mm"),
    "bode": ("H", "dB"),
}

KIND_CONVENTIONS = {
    "axial": "轴力：拉为正",
    "shear": "剪力：使微段顺时针转动为正",
    "moment": "弯矩：下侧受拉为正",
    "torque": "扭矩：右手螺旋沿 +x 为正",
    "stress": "正应力：拉为正",
    "mohr": "σ 拉为正；τ 使单元顺时针转为正",
    "deflection": "挠度：按题设正方向",
    "bode": "横轴 ω 对数刻度；幅频 20log10|H(jω)| (dB)；相频 ∠H(jω) 已解卷绕 (°)；num/den 为 s 的降幂系数",
    "truth_table": "行序 = 二进制计数（inputs[0] 为最高位）；1=真 0=假 X=无关项",
    "kmap": "列/行按 Gray 码排列（相邻格只差一位）；vars[0] 为编号最高位；1=覆盖 0=不覆盖 X=无关项",
    "spectrum": "横轴 f (Hz)、纵轴 20log10|X| (dB)；线性幅值自动转 dB",
    "polezero": "×=极点、○=零点；单位圆内为离散稳定域（连续系统看左半平面）",
    "smith": "归一化阻抗 z=Z/Z0；Γ=(z−1)/(z+1)；右端开路、左端短路、圆心 z=1 匹配",
    "timing": "每位宽度 step；高电平=1、低电平=0；y 轴刻度即信号名",
}


def fmt(value, digits=4):
    """工程记法：太多小数在图上就是噪音。"""
    if value is None:
        return ""
    try:
        number = float(value)
    except Exception:
        return str(value)
    if number != number or number in (float("inf"), float("-inf")):
        return str(number)
    if abs(number) < 1e-12:
        return "0"
    text = "%.*g" % (int(digits), number)
    return text


def _f(value, default=0.0):
    try:
        return float(value)
    except Exception:
        return default


def _title_of(panel, default_kind):
    return panel.get("title") or KIND_TITLES.get(panel.get("preset") or default_kind, default_kind)


def _unit_note(symbol, unit):
    return "%s (%s)" % (symbol, unit) if unit else symbol


def _convention_box(panel, kind, extra=None):
    """右上角说明：符号约定（+ 可能的关键极值）。"""
    box = {}
    convention = panel.get("conventions") or KIND_CONVENTIONS.get(kind)
    if convention:
        box["正方向"] = convention
    if extra:
        box.update(extra)
    return box


def _notes_for(panel, kind):
    notes = []
    for item in panel.get("footnotes") or []:
        notes.append(str(item))
    return notes


def _callout_offset(panel, value, distance=26.0):
    """标注偏移方向：默认把文字推到图形外侧。

    多图纵向排列（Q/M 共享 x 轴）时，图的上方紧邻上一个子图的标题，
    往上标注**推太远**会撞标题；但反过来朝零线一侧推，又会把文字和引线推进
    阴影填充区里（独立评审实测："引线与曲线及填充区域重叠"）。
    所以这里改成"仍然朝外侧，但贴紧曲线"：既离开填充区，也不会顶到子图标题。
    """
    if panel.get("annotate_inside"):
        return [30.0, 12.0] if value >= 0 else [30.0, -12.0]
    return [16.0, distance] if value >= 0 else [16.0, -distance]


# --------------------------------------------------------------------------
# B23-N2（生成侧）：标注候选位置的画布安全区 + 文案缩短
# --------------------------------------------------------------------------
# 尺寸全部按**输出像素**估算（默认 1400×900、dpi_scale=2 → 2800×1800、220 dpi）。
# 只看"候选文字会不会越出名义画布四边各 2%"，越界即淘汰；四个候选全越界时
# 缩短文案（去掉段名括号），不缩字号、不把标注甩到图外。
SAFE_MARGIN_FRAC = 0.02
_FIG_PX_W = 2800.0
_FIG_PX_H = 1800.0
_AXES_PX = (0.07 * _FIG_PX_W, 0.09 * _FIG_PX_H, 0.97 * _FIG_PX_W, 0.92 * _FIG_PX_H)


def _estimate_text_px(text, size):
    """按字符类别粗估文字包围盒（px）：CJK/箭头按 1em，ASCII 按 0.55em。"""
    width_em = 0.0
    for char in text:
        code = ord(char)
        if code >= 0x2E80 or char in "→←":
            width_em += 1.0
        elif char == " ":
            width_em += 0.32
        else:
            width_em += 0.55
    dpi = 220.0
    return width_em * size * dpi / 72.0, size * 1.35 * dpi / 72.0


def _shorten_callout(text):
    """`Nmax = 20 kN（AB 段→BC 段：20 → -10）` → `Nmax = 20 kN（20 → -10）`。"""
    marker = "（"
    if text.endswith("）") and marker in text:
        inner = text[text.rfind(marker) + 1:-1]
        if "：" in inner:
            return text[:text.rfind(marker)] + "（%s）" % inner.split("：", 1)[1]
    return text


def _callout_fits(xlim, ylim, anchor_x, anchor_value, offset, text, size):
    left, bottom, right, top = _AXES_PX
    span_x = (xlim[1] - xlim[0]) or 1.0
    span_y = (ylim[1] - ylim[0]) or 1.0
    px = left + (anchor_x - xlim[0]) / span_x * (right - left)
    py = bottom + (anchor_value - ylim[0]) / span_y * (top - bottom)
    dx, dy = offset
    px += dx * 220.0 / 72.0
    py += dy * 220.0 / 72.0
    width, height = _estimate_text_px(text, size)
    if dx >= 0:
        x0, x1 = px, px + width
    else:
        x0, x1 = px - width, px
    if dy >= 0:
        y0, y1 = py, py + height
    else:
        y0, y1 = py - height, py
    pad_px = 4.0
    safe_x, safe_y = SAFE_MARGIN_FRAC * _FIG_PX_W, SAFE_MARGIN_FRAC * _FIG_PX_H
    return (x0 - pad_px >= safe_x and x1 + pad_px <= _FIG_PX_W - safe_x
            and y0 - pad_px >= safe_y and y1 + pad_px <= _FIG_PX_H - safe_y)


def _choose_callout(panel, x, value, text, size, xlim, ylim):
    """在四个象限候选里挑第一个不越出画布安全区的位置；全越界则缩短文案再试。"""
    preferred = _callout_offset(panel, value, 28.0)
    dx, dy = preferred
    candidates = [(dx, dy), (dx, -dy), (-dx, dy), (-dx, -dy)]
    attempts = [text]
    shortened = _shorten_callout(text)
    if shortened != text:
        attempts.append(shortened)
    for candidate_text in attempts:
        for offset in candidates:
            if _callout_fits(xlim, ylim, x, value, offset, candidate_text, size):
                return offset, candidate_text
    return preferred, attempts[-1]


# --------------------------------------------------------------------------
# 阶梯型内力图（轴力 / 剪力 / 扭矩）：一次展开，三种学科共用
# --------------------------------------------------------------------------
def _stepped_runs(segs):
    """按正负号把连续的分段分成若干"同号段"，以便分色填充。"""
    runs = []
    for seg in segs:
        value = _f(seg.get("value"))
        sign = 1 if value > 1e-12 else (-1 if value < -1e-12 else 0)
        if runs and runs[-1]["sign"] == sign:
            runs[-1]["segs"].append(seg)
        else:
            runs.append({"sign": sign, "segs": [seg]})
    return runs


def _preset_stepped(panel, kind):
    preset = panel.get("preset") or kind
    segs_in = panel.get("segments")
    if not isinstance(segs_in, list) or not segs_in:
        # 分布载荷下的剪力/轴力是**线性变化**的，用 points 描述才自然。
        # 只认阶梯段会把这一类最常见的图挡在门外（实测踩到过），所以给 points 就转曲线画法。
        if isinstance(panel.get("points"), list) and len(panel["points"]) >= 2:
            return _preset_curve(panel, kind)
        raise ValueError("%s 预设需要非空的 segments:[{x0,x1,value}]，"
                         "或改用 points:[{x,value}]（线性变化时）" % preset)
    segments = sorted(segs_in, key=lambda item: _f(item.get("x0")))
    unit = panel.get("unit") or KIND_SYMBOLS.get(kind, ("", ""))[1]
    symbol = panel.get("symbol") or KIND_SYMBOLS.get(kind, ("N", ""))[0]
    abs_labels = bool(panel.get("abs_labels"))

    xs_all, vs_all = [], []
    for seg in segments:
        x0, x1 = _f(seg.get("x0")), _f(seg.get("x1"), _f(seg.get("x0")))
        xs_all += [x0, x1]
        vs_all.append(_f(seg.get("value")))

    series = []
    # 同号段分组 → 每组一个填充 + 一条阶梯折线（包含竖跳线与回到零线的收口）
    for run in _stepped_runs(segments):
        color = COL_POS if run["sign"] >= 0 else COL_NEG
        points_x, points_y = [], []
        for seg in run["segs"]:
            x0, x1 = _f(seg.get("x0")), _f(seg.get("x1"), _f(seg.get("x0")))
            if x1 < x0:
                x0, x1 = x1, x0
            value = _f(seg.get("value"))
            points_x += [x0, x0, x1]
            points_y += [0.0, value, value]
        points_x.append(points_x[-1])
        points_y.append(0.0)
        series.append({"kind": "area", "x": list(points_x), "y": list(points_y), "baseline": 0.0,
                       "color": color, "alpha": 0.16})
        series.append({"kind": "line", "x": list(points_x), "y": list(points_y),
                       "color": color, "width": 2.4})

    # 分段数值直接标在图上（放在零线的另一侧，避免压住图形）
    for seg in segments:
        x0, x1 = _f(seg.get("x0")), _f(seg.get("x1"), _f(seg.get("x0")))
        if x1 < x0:
            x0, x1 = x1, x0
        value = _f(seg.get("value"))
        if abs(value) < 1e-12:
            continue
        label = fmt(abs(value) if abs_labels else value)
        if unit:
            label = "%s %s" % (label, unit)
        if seg.get("label"):
            label = "%s（%s）" % (label, seg["label"])
        mid = (x0 + x1) / 2.0
        # B23-N1：段值标注与阶梯线留出净距（原来 va=bottom/top 直接把文字贴到线上，
        # 白底还切进填充区）。用 5pt 的屏幕偏移，字号、文案都不动。
        series.append({
            "kind": "annotate", "xy": [mid, value], "text": label,
            "xytext": [0.0, 5.0 if value > 0 else -5.0],
            "size": 9, "color": COL_POS if value > 0 else COL_NEG,
            "ha": "center", "va": "bottom" if value > 0 else "top", "arrow": False,
        })

    xlim = panel.get("xlim") or [min(xs_all), max(xs_all)]
    if xlim[0] == xlim[1]:
        xlim = [xlim[0], xlim[1] + 1.0]
    lo, hi = min(vs_all + [0.0]), max(vs_all + [0.0])
    if hi - lo < 1e-12:
        hi, lo = hi + 1.0, lo - 1.0
    pad = (hi - lo) * 0.26
    ylim = panel.get("ylim") or [lo - pad, hi + pad]

    # 间断跳变：只在分段之间真的不连续时标一次，且用引线引到图上（引线不会穿过文字）
    jump_annos = []
    for previous, current in zip(segments, segments[1:]):
        before, after = _f(previous.get("value")), _f(current.get("value"))
        if abs(after - before) < 1e-12:
            continue
        x = _f(current.get("x0"))
        target = max(before, after, key=abs)
        bare = "%s → %s" % (fmt(before), fmt(after))
        text = bare
        if unit:
            text = "%s %s" % (text, unit)
        anno = {
            "kind": "annotate", "xy": [x, target], "text": text,
            "xytext": _callout_offset(panel, target, 28.0),
            "size": 8.5, "color": COL_MARK,
        }
        series.append(anno)
        jump_annos.append({"x": x, "value": target, "anno": anno, "bare": bare,
                           "previous": previous, "current": current})

    # 显式极值标记（marks）：值只在图上标一次，不再另起一行汇总
    for mark in panel.get("marks") or []:
        value = _f(mark.get("value"))
        x = _f(mark.get("x"))
        text = mark.get("text")
        if not text:
            text = fmt(value)
            if unit:
                text = "%s %s" % (text, unit)
        series.append({
            "kind": "scatter", "x": [x], "y": [value], "size": 34, "color": COL_MARK,
        })
        # B22-D1 同锚去重：同一 (x, value) 上若已有跳变标注，把跳变信息并进极值标注、
        # 只画一条（原来两条共用 _callout_offset 同位输出，下面那条永不显示）。
        twin = None
        for jump in jump_annos:
            if (abs(jump["x"] - x) <= 1e-9 * max(1.0, abs(x))
                    and abs(jump["value"] - value) <= 1e-9 * max(1.0, abs(value))):
                twin = jump
                break
        if twin is not None:
            prev_label = twin["previous"].get("label")
            cur_label = twin["current"].get("label")
            via = "%s→%s：" % (prev_label, cur_label) if (prev_label and cur_label) else ""
            twin["anno"]["text"] = "%s（%s%s）" % (text, via, twin["bare"])
            continue
        anno = {
            "kind": "annotate", "xy": [x, value], "text": text,
            "size": 9, "color": COL_MARK,
        }
        anno["xytext"], anno["text"] = _choose_callout(panel, x, value, text, 9, xlim, ylim)
        series.append(anno)

    # B23-N2：合并后的标注文案更长，统一在最后按画布安全区重选位置/文案
    for jump in jump_annos:
        jump["anno"]["xytext"], jump["anno"]["text"] = _choose_callout(
            panel, jump["x"], jump["value"], jump["anno"]["text"],
            jump["anno"]["size"], xlim, ylim)

    axes = [{
        "type": "cartesian",
        "title": _title_of(panel, kind),
        "xlim": xlim,
        "ylim": ylim,
        "xlabel": panel.get("x_label") or "x",
        "ylabel": _unit_note(symbol, unit) if panel.get("ylabel") is None else panel.get("ylabel"),
        "unit": _convention_box(panel, kind),
        "grid": True,
        "legend": False,
        "series": series,
    }]
    # B23-N2：阶梯内力图左右各贴一条竖直边/长标注，tight 导出的默认留白（0.78%）
    # 在 320px 缩样上只剩 2px，看着就是顶边。给这类图声明 0.34 inch 的 pad（≈2.5%，
    # 留出 0.5% 余量抵住缩样取整），不裁内容、不缩字号，只让画布四边各留安全白边。
    return {"axes": axes, "title": panel.get("title_override"), "note": _notes_for(panel, kind),
            "pad_inches": 0.34}


# --------------------------------------------------------------------------
# 曲线型（弯矩图 / 挠曲线）
# --------------------------------------------------------------------------
def _preset_curve(panel, kind):
    preset = panel.get("preset") or kind
    if panel.get("segments") and not panel.get("points"):
        return _preset_stepped(panel, kind)
    points_in = panel.get("points")
    if not isinstance(points_in, list) or len(points_in) < 2:
        raise ValueError("%s 预设需要 points:[{x,value}]（至少 2 点），或给 segments 走阶梯图" % preset)
    points = sorted(((_f(p.get("x")), _f(p.get("value"))) for p in points_in), key=lambda item: item[0])
    unit = panel.get("unit") or KIND_SYMBOLS.get(kind, ("", ""))[1]
    symbol = panel.get("symbol") or KIND_SYMBOLS.get(kind, ("M", ""))[0]
    xs = [item[0] for item in points]
    ys = [item[1] for item in points]

    series = []
    if points[0][1] * points[-1][1] >= 0 and panel.get("fill", True):
        series.append({"kind": "area", "x": xs, "y": ys, "baseline": 0.0, "color": COL_CURVE, "alpha": 0.14})
    series.append({"kind": "line", "x": xs, "y": ys, "color": COL_CURVE, "width": 2.6})

    xlim = panel.get("xlim") or [xs[0], xs[-1]]
    lo, hi = min(ys + [0.0]), max(ys + [0.0])
    if hi - lo < 1e-12:
        hi, lo = hi + 1.0, lo - 1.0
    pad = (hi - lo) * 0.26
    ylim = panel.get("ylim") or [lo - pad, hi + pad]

    # 端值标注：两端都是 0（简支梁两端、铰支端的常态）时一个都不标——零线本来就在图上，
    # 两端各写一个一模一样的 "0 kN·m" 是典型的"同类信息重复标注"；两端同值也只标一次。
    ends = [(points[0], 1.0), (points[-1], -1.0)]
    if abs(points[0][1]) < 1e-12 and abs(points[-1][1]) < 1e-12:
        ends = []
    elif abs(points[0][1] - points[-1][1]) < 1e-12:
        ends = [(points[0], 1.0)]
    for (x, value), direction in ends:
        label = fmt(value) + ((" " + unit) if unit else "")
        # B23-N1：端值标在**曲线走势的反侧**——原来只看数值正负，
        # 左端 0 点被标在上方，正好压在陡升段上（扭矩图实测 ratio=0.14）。
        neighbor = points[1][1] if (x, value) == points[0] else points[-2][1]
        up = value >= 0
        if neighbor > value:
            up = False
        elif neighbor < value:
            up = True
        series.append({"kind": "annotate", "xy": [x, value], "text": label, "size": 9,
                       "color": COL_CURVE, "arrow": False,
                       "xytext": [direction * 6.0, 8.0 if up else -14.0]})
    extremum = max(points, key=lambda item: abs(item[1]))
    # v1.5-A3（moment）：极值从**原始输入**独立重算一遍，与排序后的绘图数据对账——
    # 排序或取极值的键写错（比如按带符号 value 而不是 |value|）会在这里变红。
    raw_extremum = None
    if kind == "moment":
        raw_items = [(_f(p.get("x")), _f(p.get("value"))) for p in points_in]
        raw_extremum = max(raw_items, key=lambda item: abs(item[1]))
    extremum_anno = None
    if extremum not in (points[0], points[-1]) and abs(extremum[1]) > 1e-12:
        label = fmt(extremum[1]) + ((" " + unit) if unit else "")
        series.append({"kind": "scatter", "x": [extremum[0]], "y": [extremum[1]],
                       "size": 34, "color": COL_MARK})
        extremum_anno = {"kind": "annotate", "xy": [extremum[0], extremum[1]], "text": label,
                         "size": 9.5, "color": COL_MARK}
        extremum_anno["xytext"], extremum_anno["text"] = _choose_callout(
            panel, extremum[0], extremum[1], label, 9.5, xlim, ylim)
        series.append(extremum_anno)

    for mark in panel.get("marks") or []:
        value, x = _f(mark.get("value")), _f(mark.get("x"))
        text = mark.get("text") or (fmt(value) + ((" " + unit) if unit else ""))
        # B22-D1 同锚去重：mark 与极值同锚时，极值标注直接采用 mark 文本（保留极值语义），
        # 不再另画一份 scatter+annotate（原来两条同位输出，实测 ratio=0.97）。
        if (extremum_anno is not None
                and abs(extremum[0] - x) <= 1e-9 * max(1.0, abs(x))
                and abs(extremum[1] - value) <= 1e-9 * max(1.0, abs(value))):
            extremum_anno["text"] = text
            continue
        series.append({"kind": "scatter", "x": [x], "y": [value], "size": 30, "color": COL_MARK})
        anno = {"kind": "annotate", "xy": [x, value], "text": text, "size": 9, "color": COL_MARK}
        anno["xytext"], anno["text"] = _choose_callout(panel, x, value, text, 9, xlim, ylim)
        series.append(anno)

    unit_box = _convention_box(panel, kind)
    if panel.get("show_extremum", False):
        unit_box = _convention_box(panel, kind, {
            "极值": "%s%s @x=%s" % (fmt(extremum[1]), (" " + unit) if unit else "", fmt(extremum[0])),
        })
    axes = [{
        "type": "cartesian",
        "title": _title_of(panel, kind),
        "xlim": xlim,
        "ylim": ylim,
        "xlabel": panel.get("x_label") or "x",
        "ylabel": _unit_note(symbol, unit) if panel.get("ylabel") is None else panel.get("ylabel"),
        "unit": unit_box,
        "grid": True,
        "legend": False,
        "series": series,
    }]
    if kind == "moment" and raw_extremum is not None:
        tol = 1e-9 * max(1.0, abs(extremum[1]), abs(raw_extremum[1]))
        return {"axes": axes, "title": panel.get("title_override"), "note": _notes_for(panel, kind),
                "checks": [{"name": "moment 极值与原始输入回代一致",
                            "pass": (abs(extremum[0] - raw_extremum[0]) <= 1e-9 * max(1.0, abs(extremum[0]))
                                     and abs(extremum[1] - raw_extremum[1]) <= tol),
                            "note": "绘图用 %s@x=%s，原始输入重算 %s@x=%s（阈 %.1e）"
                                    % (fmt(extremum[1]), fmt(extremum[0]),
                                       fmt(raw_extremum[1]), fmt(raw_extremum[0]), tol)}]}
    return {"axes": axes, "title": panel.get("title_override"), "note": _notes_for(panel, kind)}


# --------------------------------------------------------------------------
# 应力分布（横轴 σ，纵轴截面高度 y）
# --------------------------------------------------------------------------
def _preset_stress(panel, kind="stress"):
    dist_in = panel.get("dist")
    if not isinstance(dist_in, list) or len(dist_in) < 2:
        raise ValueError("stress 预设需要 dist:[{y,sigma}]（至少 2 点）")
    dist = sorted(((_f(p.get("y")), _f(p.get("sigma"))) for p in dist_in), key=lambda item: item[0])
    unit = panel.get("unit") or "MPa"
    ys = [item[0] for item in dist]
    sigmas = [item[1] for item in dist]

    lo, hi = min(sigmas + [0.0]), max(sigmas + [0.0])
    span = hi - lo or 1.0
    # 左侧留出画截面示意的余量；右侧留出标注余量
    xlim = panel.get("xlim") or [lo - span * 0.62, hi + span * 0.30]
    ylo, yhi = min(ys), max(ys)
    yspan = (yhi - ylo) or 1.0
    ylim = panel.get("ylim") or [ylo - yspan * 0.16, yhi + yspan * 0.16]

    shape = str(panel.get("type") or "linear")
    curve = []
    if shape == "parabolic":
        steps = 60
        s0, s1 = dist[0][1], dist[-1][1]
        for index in range(steps + 1):
            t = index / float(steps)
            y = ylo + (yhi - ylo) * t
            sigma = s0 + (s1 - s0) * (1.0 - (2.0 * t - 1.0) ** 2)
            curve.append((y, sigma))
    else:
        curve = list(dist)

    fill_points = [[0.0, curve[0][0]]] + [[sigma, y] for y, sigma in curve] + [[0.0, curve[-1][0]]]
    face = COL_POS if curve[-1][1] >= 0 else COL_NEG
    series = [
        {"kind": "polygon", "xy": fill_points, "facecolor": face, "color": face,
         "alpha": 0.20, "closed": True},
        {"kind": "line", "x": [sigma for _, sigma in curve], "y": [y for y, _ in curve],
         "color": COL_CURVE, "width": 2.6},
        # σ = 0 的轴线必须真的画在 σ = 0
        {"kind": "vline", "x": 0.0, "color": COL_AXIS, "width": 1.8},
    ]

    neutral = panel.get("neutral_axis")
    if neutral is None and ylo <= 0.0 <= yhi:
        neutral = 0.0
    if neutral is not None:
        series.append({"kind": "hline", "y": _f(neutral), "color": COL_AXIS, "width": 1.2,
                       "style": (0, (6, 4))})
        # B23-N1：文字与中性轴虚线留 4pt 净距（原来 va=bottom 让字底直接压在虚线上）
        series.append({"kind": "annotate", "xy": [xlim[1], _f(neutral)], "text": "中性轴 σ=0",
                       "xytext": [0.0, 4.0 if _f(neutral) >= 0 else -4.0],
                       "size": 8.5, "color": COL_MUTED, "ha": "right", "arrow": False,
                       "va": "bottom" if _f(neutral) >= 0 else "top"})

    # 截面示意（放在左侧留白里，不与曲线重叠）
    section_x0 = xlim[0] + span * 0.10
    section_x1 = xlim[0] + span * 0.34
    series.append({"kind": "polygon",
                   "xy": [[section_x0, ylo], [section_x1, ylo], [section_x1, yhi], [section_x0, yhi]],
                   "facecolor": "#e8ecf1", "color": COL_MUTED, "alpha": 0.9, "closed": True})
    series.append({"kind": "text", "xy": [(section_x0 + section_x1) / 2.0, yhi + yspan * 0.06],
                   "text": "截面", "size": 8.5, "color": COL_MUTED, "ha": "center", "va": "bottom"})

    # 上下边缘应力：各自朝远离 σ=0 轴的方向标注，不会压住曲线
    for index in (0, len(dist) - 1):
        y, sigma = dist[index]
        label = "%s %s" % (fmt(sigma), unit)
        outward = 1 if sigma >= 0 else -1
        series.append({"kind": "scatter", "x": [sigma], "y": [y], "size": 26,
                       "color": COL_POS if sigma >= 0 else COL_NEG})
        series.append({"kind": "annotate", "xy": [sigma, y], "text": label,
                       "xytext": [outward * 22, 4 if y >= 0 else -14], "size": 9,
                       "color": COL_POS if sigma >= 0 else COL_NEG})

    axes = [{
        "type": "cartesian",
        "title": _title_of(panel, kind),
        "xlim": xlim,
        "ylim": ylim,
        "xlabel": panel.get("x_label") or ("σ (%s)" % unit),
        "ylabel": panel.get("y_label") or "y（截面高度）",
        "unit": _convention_box(panel, kind),
        "grid": True,
        "legend": False,
        "series": series,
    }]
    return {"axes": axes, "title": panel.get("title_override"), "note": _notes_for(panel, kind)}


# --------------------------------------------------------------------------
# 莫尔应力圆：等比例是硬要求
# --------------------------------------------------------------------------
def _preset_mohr(panel, kind="mohr"):
    sx = _f(panel.get("sigma_x"))
    sy = _f(panel.get("sigma_y"))
    txy = _f(panel.get("tau_xy"))
    unit = panel.get("unit") or "MPa"
    cx = (sx + sy) / 2.0
    radius = math.hypot((sx - sy) / 2.0, txy)
    s1, s2 = cx + radius, cx - radius
    lim = max(radius * 1.28, abs(cx) + radius * 1.12, 1e-9)
    # 等比例 + x/y 跨度相同 ⇒ 圆一定是正圆；画框自动居中，不会偏上或留空
    xlim = [cx - lim, cx + lim]
    ylim = [-lim, lim]

    series = [
        # τ 轴（σ = 0 的竖脊）必须落在 σ = 0，而不是画框边缘
        {"kind": "vline", "x": 0.0, "color": COL_AXIS, "width": 1.6},
        {"kind": "hline", "y": 0.0, "color": COL_AXIS, "width": 1.6},
        {"kind": "circle", "center": [cx, 0.0], "r": radius, "color": COL_CURVE, "width": 2.6},
    ]

    def outward(point_x, point_y, distance=30.0):
        """把标注推到圆的**外侧**，保证不压圆弧。"""
        dx, dy = point_x - cx, point_y - 0.0
        norm = math.hypot(dx, dy) or 1.0
        return [dx / norm * distance, dy / norm * distance]

    # 圆心：标注放到左下（远离直径线 AB），并带引线
    series.append({"kind": "scatter", "x": [cx], "y": [0.0], "size": 28, "color": COL_AXIS})
    # B23-N1：再往左下让，避开 τ 轴竖线与直径线 AB 的虚线段（原来实测 ratio=0.039）
    series.append({"kind": "annotate", "xy": [cx, 0.0], "text": "O′(%s, 0)" % fmt(cx),
                   "xytext": [-28, -46], "size": 8.5, "color": COL_MUTED})

    # 代表点 A(σx, τxy)、B(σy, −τxy)：直径线 + 外推标注
    for point_x, point_y, name in ((sx, txy, "A"), (sy, -txy, "B")):
        series.append({"kind": "line", "x": [cx, point_x], "y": [0.0, point_y],
                       "color": "#b98a8a", "width": 1.2, "style": (0, (5, 4))})
        series.append({"kind": "scatter", "x": [point_x], "y": [point_y], "size": 30, "color": COL_MARK})
        series.append({"kind": "annotate", "xy": [point_x, point_y],
                       "text": "%s(%s, %s)" % (name, fmt(point_x), fmt(point_y)),
                       "xytext": outward(point_x, point_y), "size": 8.5, "color": COL_MARK})

    # 主应力点：位置用实心点标出，数值统一放在图上方说明带（不重复标注）
    for value in (s1, s2):
        series.append({"kind": "scatter", "x": [value], "y": [0.0], "size": 26, "color": COL_AXIS})
    series.append({"kind": "scatter", "x": [cx], "y": [radius], "size": 24, "color": COL_MUTED})
    # "τmax" 抬到圆弧上方一点：正好写在圆顶点上时，文字会与圆弧笔画叠在一起糊成一片（独立评审实测）
    series.append({"kind": "text", "xy": [cx, radius * 1.08 + 0.6], "text": "τmax", "size": 8.5,
                   "color": COL_MUTED, "ha": "center", "va": "bottom"})
    # σ₁ / σ₂ 正好落在圆与 σ 轴的交点上，所以必须**沿 σ 轴向外**推出去，否则会压住圆弧
    # 注意用 ASCII 的 σ1 / σ2：U+2081/U+2082 下标字符在两套字体里都会渲染成空心方框（独立评审实测）
    series.append({"kind": "annotate", "xy": [s1, 0.0], "text": "σ1", "size": 9,
                   "color": COL_AXIS, "xytext": [10.0, -20.0], "arrow": False})
    series.append({"kind": "annotate", "xy": [s2, 0.0], "text": "σ2", "size": 9,
                   "color": COL_AXIS, "xytext": [-10.0, -20.0], "arrow": False})

    axes = [{
        "type": "cartesian",
        "title": _title_of(panel, kind),
        "xlim": xlim,
        "ylim": ylim,
        "aspect": "equal",
        "xlabel": "σ (%s)" % unit,
        "ylabel": "τ (%s)" % unit,
        "unit": {
            "σ1": "%s %s" % (fmt(s1), unit),
            "σ2": "%s %s" % (fmt(s2), unit),
            "τmax": "%s %s" % (fmt(radius), unit),
        },
        "legend": False,
        "series": series,
    }]
    # v1.5-A3：主应力用不变量二次方程独立复解（λ²−(σx+σy)λ+(σxσy−τxy²)=0），
    # 与主路径「圆心 ± 半径」互为两条路径；任一处写错都会在这里变红。
    half_trace = (sx + sy) * 0.5
    root = math.sqrt(max(half_trace * half_trace - (sx * sy - txy * txy), 0.0))
    s1_e, s2_e = half_trace + root, half_trace - root
    tol = 1e-9 * max(1.0, abs(s1), abs(s2), abs(radius))
    mohr_checks = [
        {"name": "mohr σ1/σ2 与不变量二次方程独立复解一致", "pass": abs(s1 - s1_e) <= tol and abs(s2 - s2_e) <= tol,
         "note": "主路径 圆心±半径 = %s/%s，复解 %s/%s（阈 %.1e）" % (fmt(s1), fmt(s2), fmt(s1_e), fmt(s2_e), tol)},
        {"name": "mohr 不变量 σ1+σ2=σx+σy", "pass": abs((s1 + s2) - (sx + sy)) <= tol,
         "note": "σ1+σ2=%s，σx+σy=%s（阈 %.1e）" % (fmt(s1 + s2), fmt(sx + sy), tol)},
        {"name": "mohr τmax=(σ1−σ2)/2", "pass": abs(radius - (s1 - s2) * 0.5) <= tol,
         "note": "τmax=%s，(σ1−σ2)/2=%s（阈 %.1e）" % (fmt(radius), fmt((s1 - s2) * 0.5), tol)},
    ]
    return {"axes": axes, "title": panel.get("title_override"), "note": _notes_for(panel, kind),
            "checks": mohr_checks}


# --------------------------------------------------------------------------
# 电工电子预设（信号系统 / 模电 / 数电）：与力学预设同一契约——
# 纯函数、数据 → 通用图元，不 import 渲染层。频响计算只用纯 Python 复数运算，
# 并按铁律 3 走两条独立算法（直接幂和 vs Horner）逐点互检。
# --------------------------------------------------------------------------
_GRAY1 = [0, 1]
_GRAY2 = [0, 1, 3, 2]


def _cyclic_interval(values, size):
    """去重后的 values 是否构成模 size 环上的连续区间（允许跨边界环绕）。

    卡诺图的行/列按**循环** Gray 码排布（_GRAY1/_GRAY2 的首尾也相邻），所以
    "环上连续"就等价于"这一维上能圈成一个合法块"——4 变量图取行 {0,3} 是
    跨边界环绕的合法 2 格组，而 {0,2}（对角）不是。
    """
    vs = sorted(set(values))
    k = len(vs)
    if k == 0 or k > size:
        return False
    if k == 1:
        return True
    gaps = [t for t in range(k - 1) if vs[t + 1] != vs[t] + 1]
    if not gaps:
        return True
    if len(gaps) == 1 and vs[0] == 0 and vs[-1] == size - 1:
        # 唯一断口的环绕段：[0..j] ∪ [x..size-1]，两段各自连续
        t = gaps[0]
        return k == (vs[t] + 1) + (size - vs[t + 1])
    return False


def _eval_poly_power(coeffs, s):
    """降幂系数在 s 处求值（直接幂和法）。"""
    total = 0j
    degree = len(coeffs) - 1
    for k, c in enumerate(coeffs):
        total += c * (s ** (degree - k))
    return total


def _eval_poly_horner(coeffs, s):
    """同一求值的 Horner 法（第二条独立算法，用于互检）。"""
    total = 0j
    for c in coeffs:
        total = total * s + c
    return total


def _complex_of(value):
    """接受 {'re':..,'im':..} 或实数。"""
    if isinstance(value, dict):
        return complex(_f(value.get("re")), _f(value.get("im")))
    return complex(_f(value), 0.0)


def _preset_bode(panel):
    num = panel.get("num")
    den = panel.get("den")
    if not isinstance(num, list) or not isinstance(den, list) or not num or not den:
        raise ValueError("bode 需要 num[] 与 den[]（H(s) 的降幂系数，最高次在前，如 H=100/(s^2+2s+100) 传 num:[100], den:[1,2,100]）")
    num = [_f(item) for item in num]
    den = [_f(item) for item in den]
    if max(abs(item) for item in den) == 0:
        raise ValueError("den 全为 0：分母是零多项式")
    while len(num) > 1 and abs(num[0]) < 1e-15:
        num.pop(0)
    if max(abs(item) for item in num) == 0:
        raise ValueError("num 全为 0：零传递函数没有 Bode 图")
    points = int(panel.get("points") or 81)
    if points < 10 or points > 1001:
        raise ValueError("points 应在 10~1001（当前 %d）" % points)
    wmin = _f(panel.get("wmin"), 1e-2)
    wmax = _f(panel.get("wmax"), 1e4)
    if wmin <= 0 or wmax <= wmin:
        raise ValueError("要求 wmin > 0 且 wmax > wmin（当前 %g ~ %g）" % (wmin, wmax))
    unit = panel.get("unit") or "rad/s"

    ws = []
    mag_db = []
    phase_deg = []
    worst = 0.0
    step = (math.log10(wmax) - math.log10(wmin)) / (points - 1)
    previous = None
    for k in range(points):
        w = 10 ** (math.log10(wmin) + k * step)
        s = 1j * w
        direct = _eval_poly_power(num, s) / _eval_poly_power(den, s)
        horner = _eval_poly_horner(num, s) / _eval_poly_horner(den, s)
        worst = max(worst, abs(direct - horner) / max(1.0, abs(horner)))
        ws.append(w)
        mag_db.append(20.0 * math.log10(max(abs(direct), 1e-300)))
        angle = math.degrees(cmath.phase(direct))
        if previous is not None:
            while angle - previous > 180.0:
                angle -= 360.0
            while angle - previous < -180.0:
                angle += 360.0
        phase_deg.append(angle)
        previous = angle
    # v1.5-A3：互检从 raise 改为 checks——失败不再整图报废，而是红 check + ok=false，
    # 注入错误时能在返回体里看到是哪条判据红了。
    bode_checks = [{"name": "bode 频响双算法互检（直接幂和 vs Horner）", "pass": worst <= 1e-9,
                    "note": "最大相对差 %.3g（阈值 1e-9）" % worst}]

    series_mag = [{"kind": "line", "x": ws, "y": mag_db, "width": 2.0, "color": COL_CURVE}]
    series_phase = [{"kind": "line", "x": ws, "y": phase_deg, "width": 2.0, "color": COL_CURVE}]
    corners_text = ""
    for kind_name, values, color in (("极点", panel.get("poles"), COL_MARK),
                                     ("零点", panel.get("zeros"), "#3f9a5a")):
        if not isinstance(values, list):
            continue
        for item in values:
            root = _complex_of(item)
            corner = abs(root)
            if corner <= 0 or not (wmin <= corner <= wmax):
                continue
            corners_text += "%s |s|=%.3g  " % (kind_name, corner)
            series_mag.append({"kind": "vline", "x": corner, "color": color, "style": "--", "width": 1.2})
            series_phase.append({"kind": "vline", "x": corner, "color": color, "style": "--", "width": 1.2})
    notes = ["自检：直接幂和与 Horner 两种独立求值逐点互检，最大相对差 %.3g（阈值 1e-9，判定见 checks）" % worst]
    if abs(den[-1]) > 1e-15:
        notes.append("直流增益 20log10|H(0)| = %.4g dB" % (20.0 * math.log10(max(abs(num[-1] / den[-1]), 1e-300))))
    else:
        notes.append("den 常数项为 0（含积分环节 s），直流增益无定义")
    if corners_text:
        notes.append("转折频率（红虚线）：%s" % corners_text)
    notes.append("渐近线斜率：每极点 -20dB/dec，每零点 +20dB/dec（建议用 solve_math op=roots 复核极零点）")
    notes += _notes_for(panel, "bode")
    axes = [
        {"type": "logx", "title": (_title_of(panel, "bode") + " — 幅频特性") if not panel.get("title_override")
         else "幅频特性", "xlabel": "ω (%s)" % unit, "ylabel": "|H| (dB)",
         "legend": False, "series": series_mag},
        {"type": "logx", "title": "相频特性", "xlabel": "ω (%s)" % unit, "ylabel": "∠H (°)",
         "legend": False, "series": series_phase},
    ]
    return {"axes": axes, "title": panel.get("title_override"), "note": notes,
            "checks": bode_checks}


def _preset_truth_table(panel):
    inputs = panel.get("inputs")
    if not isinstance(inputs, list) or not inputs or len(inputs) > 8:
        raise ValueError("truth_table 需要 inputs（1~8 个变量名）")
    outputs = panel.get("outputs")
    if not isinstance(outputs, list) or not outputs:
        raise ValueError("truth_table 需要 outputs：[{\"name\":\"F\",\"rows\":[\"0\",\"1\",...]}]，rows 长度 = 2^n")
    expected_rows = 1 << len(inputs)
    columns = [str(item) for item in inputs]
    all_rows = []
    for index in range(expected_rows):
        all_rows.append([str((index >> (len(inputs) - 1 - k)) & 1) for k in range(len(inputs))])
    for entry in outputs:
        if not isinstance(entry, dict) or "rows" not in entry:
            raise ValueError("每个 output 都要有 name 和 rows")
        name = str(entry.get("name") or "F")
        rows = [str(item) for item in (entry.get("rows") or [])]
        if len(rows) != expected_rows:
            raise ValueError("输出 %s 的 rows 长度 %d ≠ 2^%d = %d（行序 = 二进制计数，%s 为最高位）"
                             % (name, len(rows), len(inputs), expected_rows, inputs[0]))
        for k, item in enumerate(rows):
            if item not in ("0", "1", "X", "x"):
                raise ValueError("输出 %s 第 %d 行取值 %r 只能是 0 / 1 / X" % (name, k, item))
        columns.append(name)
        for k in range(expected_rows):
            all_rows[k].append(rows[k].upper())
    notes = ["行序 = 二进制计数（%s 为最高位）；X = 无关项" % inputs[0]]
    notes.append("化简请配 solve_math op=logic（真值表全遍历等价复核）")
    notes += _notes_for(panel, "truth_table")
    # B22-D3a 尺寸意图：表格正文填满"声明的数据窗口"的 88% 高、92% 宽并居中（axes 分数）。
    # 窗口跨度被压扁时表格同步变小——绑定是规格的一部分，不是渲染巧合；
    # 基线时 row_scale=1.4 的表只占画布纵向 18%（体检门 ≥55%）。
    xlim = panel.get("xlim") or [0.0, 1.0]
    ylim = panel.get("ylim") or [0.0, 1.0]
    span_x = max(float(xlim[1]) - float(xlim[0]), 1e-9)
    span_y = max(float(ylim[1]) - float(ylim[0]), 1e-9)
    fill_w = 0.92 * min(1.0, span_x)
    fill_h = 0.88 * min(1.0, span_y)
    table_bbox = [0.5 - fill_w / 2.0, 0.5 - fill_h / 2.0, fill_w, fill_h]
    series = [{"kind": "table", "columns": columns, "rows": all_rows,
               "size": float(panel.get("size") or 10.0), "bbox": table_bbox}]
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "truth_table"),
        "xlim": xlim, "ylim": ylim, "legend": False, "series": series,
    }]
    return {"axes": axes, "title": panel.get("title_override"), "note": notes}


def _preset_kmap(panel):
    vars_in = panel.get("vars")
    if not isinstance(vars_in, list) or len(vars_in) not in (2, 3, 4):
        raise ValueError("kmap 需要 vars（2~4 个变量名）")
    n = len(vars_in)
    row_bits = 1 if n in (2, 3) else 2
    col_bits = n - row_bits
    gray_row = _GRAY1 if row_bits == 1 else _GRAY2
    gray_col = _GRAY1 if col_bits == 1 else _GRAY2
    minterms = [int(item) for item in (panel.get("minterms") or [])]
    dontcares = [int(item) for item in (panel.get("dontcares") or [])]
    total = 1 << n
    for item in minterms + dontcares:
        if not 0 <= item < total:
            raise ValueError("最小项 %d 超出 %d 个变量的编号范围（0~%d）" % (item, n, total - 1))
    value_of = {}
    for item in range(total):
        value_of[item] = "X" if item in dontcares else ("1" if item in minterms else "0")

    series = []
    cell_w, cell_h = 1.0, 1.0
    cols_count = len(gray_col)
    rows_count = len(gray_row)
    # 网格：row r 在 y 方向自上而下（第 0 行在最上），col c 自左向右
    for r in range(rows_count):
        for c in range(cols_count):
            index = (gray_row[r] << col_bits) | gray_col[c]
            x0, y0 = c * cell_w, -(r + 1) * cell_h
            series.append({"kind": "polygon",
                           "xy": [[x0, y0], [x0 + cell_w, y0], [x0 + cell_w, y0 + cell_h], [x0, y0 + cell_h]],
                           "facecolor": "#dcebff" if value_of[index] == "1" else ("#eeeeee" if value_of[index] == "X" else "white"),
                           "edgecolor": COL_AXIS, "closed": True})
            series.append({"kind": "text", "xy": [x0 + cell_w / 2, y0 + cell_h / 2],
                           "text": value_of[index], "size": 13, "color": COL_AXIS})
            series.append({"kind": "text", "xy": [x0 + 0.12, y0 + 0.12],
                           "text": str(index), "size": 7, "color": COL_MUTED, "ha": "left", "va": "bottom"})
    # 列头（Gray 码）与行头
    col_label = "".join(str(item) for item in vars_in[row_bits:])
    row_label = "".join(str(item) for item in vars_in[:row_bits])
    for c in range(cols_count):
        code = "".join(str(bit) for bit in [(gray_col[c] >> (col_bits - 1 - k)) & 1 for k in range(col_bits)])
        series.append({"kind": "text", "xy": [c * cell_w + cell_w / 2, 0.35],
                       "text": code, "size": 10, "color": COL_AXIS, "ha": "center"})
    series.append({"kind": "text", "xy": [cols_count * cell_w / 2, 0.8],
                   "text": col_label, "size": 11, "color": COL_AXIS, "ha": "center"})
    for r in range(rows_count):
        code = "".join(str(bit) for bit in [(gray_row[r] >> (row_bits - 1 - k)) & 1 for k in range(row_bits)])
        series.append({"kind": "text", "xy": [-0.30, -(r + 0.5) * cell_h],
                       "text": code, "size": 10, "color": COL_AXIS, "ha": "center"})
    series.append({"kind": "text", "xy": [-0.58, -(rows_count * cell_h) / 2],
                   "text": row_label, "size": 11, "color": COL_AXIS, "ha": "center"})

    # 分组：每组 = 一组 cell 编号，同色半透明覆盖（覆盖在格子上形成"块"的观感）。
    # v1.5-A1：分组必须校验合法性——卡诺图圈错（含 0 的格 / 3 格组 / 对角 / 非相邻）
    # 是数电核心考点，绝不能照画涂色装作正确。校验三条：①组内无 0 格（全 1、全 X、
    # 1+X 混组都合法——X 是无关项，可当 1 用）②格数 = 2^m ③组在 Gray 环上是矩形块
    # （行、列各自构成循环连续区间，含跨边界环绕）。非法组**照样画图**，但逐格红框
    # 标出，并在 checks 逐组记 pass=false（figure 层汇总为 ok=false + 中文 error）。
    groups = panel.get("groups")
    group_checks = []
    invalid_groups = []
    if isinstance(groups, list):
        for k, group in enumerate(groups):
            if not isinstance(group, list):
                raise ValueError("groups[%d] 必须是 cell 编号列表" % k)
            cells = []
            for item in group:
                index = int(item)
                if not 0 <= index < total:
                    raise ValueError("groups[%d] 里的 cell 编号 %d 越界" % (k, index))
                cells.append(index)
            label = "第 %d 组 [%s]" % (k + 1, ",".join(str(c) for c in cells))
            reasons = []
            if not cells:
                reasons.append("空组")
            if len(set(cells)) != len(cells):
                reasons.append("组内有重复格")
            zero_cells = [c for c in cells if value_of[c] == "0"]
            if zero_cells:
                reasons.append("含非 1 格（%s 的值为 0），不能成组"
                               % "、".join("minterm %d" % c for c in zero_cells[:4]))
            size_pow = bool(cells) and (len(cells) & (len(cells) - 1)) == 0
            if cells and not size_pow:
                reasons.append("格数 %d 不是 2^m（只能圈 1/2/4/8/16 格）" % len(cells))
            if size_pow and not reasons:
                rows_of = [gray_row.index(c >> col_bits) for c in cells]
                cols_of = [gray_col.index(c & ((1 << col_bits) - 1)) for c in cells]
                a, b = len(set(rows_of)), len(set(cols_of))
                if a * b != len(cells):
                    # 如 [0,15]：两格占 2×2 网格的两角，行列各自"连续"但合不成完整块
                    reasons.append("格数与矩形形状不符：%d 格占 %d×%d 网格（矩形块必须取满 行×列 全部格子）"
                                   % (len(cells), a, b))
                elif not (_cyclic_interval(rows_of, rows_count) and _cyclic_interval(cols_of, cols_count)):
                    reasons.append("组内格子在 Gray 环上不构成矩形块（行/列两个方向都必须是"
                                   "循环连续段，允许跨边界环绕；对角与非相邻格不能成组）")
            ok_group = not reasons
            color = GROUP_COLORS[k % len(GROUP_COLORS)]
            if ok_group:
                for c in cells:
                    r = gray_row.index(c >> col_bits)
                    cc = gray_col.index(c & ((1 << col_bits) - 1))
                    x0, y0 = cc * cell_w, -(r + 1) * cell_h
                    series.append({"kind": "polygon",
                                   "xy": [[x0 + 0.06, y0 + 0.06], [x0 + cell_w - 0.06, y0 + 0.06],
                                          [x0 + cell_w - 0.06, y0 + cell_h - 0.06], [x0 + 0.06, y0 + cell_h - 0.06]],
                                   "facecolor": color, "edgecolor": color, "alpha": 0.3, "closed": True})
            else:
                invalid_groups.append((k, cells, "；".join(reasons)))
                for c in cells:
                    r = gray_row.index(c >> col_bits)
                    cc = gray_col.index(c & ((1 << col_bits) - 1))
                    x0, y0 = cc * cell_w, -(r + 1) * cell_h
                    series.append({"kind": "polygon",
                                   "xy": [[x0 + 0.03, y0 + 0.03], [x0 + cell_w - 0.03, y0 + 0.03],
                                          [x0 + cell_w - 0.03, y0 + cell_h - 0.03], [x0 + 0.03, y0 + cell_h - 0.03]],
                                   "facecolor": "none", "edgecolor": "#c62828", "alpha": 0.95,
                                   "width": 3.2, "closed": True})
                if cells:
                    mid_r = sum(gray_row.index(c >> col_bits) for c in cells) / float(len(cells))
                    mid_c = sum(gray_col.index(c & ((1 << col_bits) - 1)) for c in cells) / float(len(cells))
                    series.append({"kind": "text",
                                   "xy": [mid_c * cell_w + cell_w / 2, -(mid_r + 0.5) * cell_h],
                                   "text": "非法组", "size": 9, "color": "#c62828"})
            group_checks.append({
                "name": "kmap %s 分组合法" % label,
                "pass": ok_group,
                "note": ("；".join(reasons) if reasons else
                         "%d 格（2^m）、无 0 格、Gray 环上矩形块（含跨边界环绕）" % len(cells)),
            })
        if invalid_groups:
            notes_groups = ("分组 %d 个，其中 %d 个非法（红框标出）：%s"
                            % (len(groups), len(invalid_groups),
                               "；".join("第 %d 组：%s" % (k + 1, why) for k, _c, why in invalid_groups)))
        else:
            notes_groups = "分组 %d 个：同色块为一组（每组 2^m 格、Gray 环上矩形块，含跨边界环绕）" % len(groups)
    else:
        notes_groups = "未给 groups：请自行按最简覆盖画组，或配 solve_math op=logic 的化简结果"

    box = {"变量": "%s（vars[0]=%s 为编号最高位）" % (", ".join(vars_in), vars_in[0])}
    if panel.get("expression"):
        box["化简式"] = str(panel["expression"])
    extra = {"说明": notes_groups}
    # B22-D3b 尺寸意图：方形图表配方形画布；数据窗口对称于网格中心（墨点重心=格子，
    # 窗口对称于格子，重心才落在画布中线上——基线窗口左伸 1.2 右伸 0.2，cx=0.76）。
    grid_cx = cols_count * cell_w / 2.0
    half_x = cols_count * cell_w / 2.0 + 1.0
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "kmap"),
        "xlim": [grid_cx - half_x, grid_cx + half_x],
        "ylim": [-(rows_count * cell_h) - 0.5, 1.2],
        "aspect": "equal", "axis_off": True, "legend": False, "series": series,
    }]
    notes = [item for item in (box.get("变量"), box.get("化简式")) if item]
    notes.append(notes_groups)
    notes += _notes_for(panel, "kmap")
    return {"axes": axes, "title": panel.get("title_override"), "note": notes,
            "checks": group_checks, "width": 1250, "height": 1150}


# --------------------------------------------------------------------------
# M3 预设：spectrum / polezero / smith / timing（信号·DSP·高频·数字）
# --------------------------------------------------------------------------
def _complex_of_m3(value):
    """复数容忍输入：数字、"a+bj" 字符串、{"re","im"}、[re,im]。"""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return complex(float(value), 0.0)
    if isinstance(value, str):
        return complex(value.replace(" ", ""), )
    if isinstance(value, dict):
        return complex(float(value.get("re", 0.0)), float(value.get("im", 0.0)))
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return complex(float(value[0]), float(value[1]))
    raise ValueError("复数要写 数字 / \"a+bj\" / {\"re\":..,\"im\":..} / [re,im]，收到 %r" % (value,))


def _preset_spectrum(panel):
    """频谱图：freqs + mags（线性，自动转 dB）或 mags_db。数据可直接来自 signal_analyze op=dft。"""
    freqs = panel.get("freqs")
    if not isinstance(freqs, list) or not freqs:
        raise ValueError("spectrum 需要 freqs（非空数字数组，Hz）")
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in freqs):
        raise ValueError("freqs 必须是数字数组")
    mags_db = panel.get("mags_db")
    if mags_db is None:
        mags = panel.get("mags")
        if not isinstance(mags, list) or len(mags) != len(freqs):
            raise ValueError("spectrum 需要 mags（与 freqs 等长的线性幅值数组）或 mags_db")
        mags_db = [20.0 * math.log10(max(float(v), 1e-12)) for v in mags]
    elif not isinstance(mags_db, list) or len(mags_db) != len(freqs):
        raise ValueError("mags_db 必须与 freqs 等长")
    mags_db = [float(v) for v in mags_db]
    floor_db = float(panel.get("db_floor") or max(mags_db) - 80.0)
    mags_db = [max(v, floor_db) for v in mags_db]
    stem_w = max((max(freqs) - min(freqs)) or 1.0, 1.0) * 0.04
    series = []
    for f, m in zip(freqs, mags_db):
        series.append({"kind": "line", "x": [f, f], "y": [floor_db, m],
                       "color": COL_CURVE, "width": 2.5, "label": None})
    series.append({"kind": "scatter", "x": list(freqs), "y": mags_db,
                   "color": COL_MARK, "size": 4, "label": None})
    series.append({"kind": "line", "x": [min(freqs) - stem_w, max(freqs) + stem_w],
                   "y": [floor_db, floor_db], "color": COL_AXIS, "width": 1.0, "label": None})
    for f, m in zip(freqs, mags_db):
        if m > floor_db + 3.0:
            # B23-N1：数值与谱线顶端留 4pt 净距（原来字底正好压在竖线端点上，实测 gap=0）
            series.append({"kind": "annotate", "xy": [f, m], "text": fmt(m, 3),
                           "xytext": [0.0, 4.0], "size": 8, "color": COL_AXIS,
                           "ha": "center", "va": "bottom", "arrow": False})
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "spectrum"),
        "xlim": [min(freqs) - stem_w * 3, max(freqs) + stem_w * 3],
        "ylim": [floor_db - (max(mags_db) - floor_db) * 0.15, max(mags_db) + (max(mags_db) - floor_db) * 0.2],
        "xlabel": "f (Hz)", "ylabel": "幅值 (dB)", "series": series,
    }]
    window = panel.get("window")
    notes = ["幅值 20·log10|X|（dB）；线性幅值自动转 dB" if panel.get("mags_db") is None
             else "幅值已按 dB 给出"]
    if window:
        notes.append("窗函数：%s——旁瓣/主瓣宽度由窗决定" % window)
    notes += _notes_for(panel, "spectrum")
    return {"axes": axes, "title": panel.get("title_override"), "note": notes}


def _preset_polezero(panel):
    """零极点图：s 平面（含单位圆与稳定域说明）；poles/zeros 接受复数容忍输入。"""
    poles_raw = panel.get("poles") or []
    zeros_raw = panel.get("zeros") or []
    poles = [_complex_of_m3(v) for v in poles_raw]
    zeros = [_complex_of_m3(v) for v in zeros_raw]
    if not poles and not zeros:
        raise ValueError("polezero 需要 poles / zeros 至少一项")
    all_roots = poles + zeros
    span = max([1.4] + [1.15 * max(abs(r.real), abs(r.imag), 0.5) for r in all_roots])
    unit = [{"kind": "line",
             "x": [math.cos(2 * math.pi * i / 180.0) for i in range(181)],
             "y": [math.sin(2 * math.pi * i / 180.0) for i in range(181)],
             "color": COL_AXIS, "width": 1.2, "label": None}]
    series = unit + [
        {"kind": "line", "x": [-span, span], "y": [0, 0], "color": COL_MUTED, "width": 0.8, "label": None},
        {"kind": "line", "x": [0, 0], "y": [-span, span], "color": COL_MUTED, "width": 0.8, "label": None},
        {"kind": "scatter", "x": [r.real for r in zeros], "y": [r.imag for r in zeros],
         "color": "#2f6fbf", "size": 7, "label": "零点 ○" if zeros else None},
        {"kind": "scatter", "x": [r.real for r in poles], "y": [r.imag for r in poles],
         "color": COL_MARK, "size": 7, "label": "极点 ×" if poles else None},
    ]
    for r in zeros:
        series.append({"kind": "text", "xy": [r.real, r.imag], "text": "○", "size": 13,
                       "color": "#2f6fbf", "va": "center", "ha": "center"})
    for r in poles:
        series.append({"kind": "text", "xy": [r.real, r.imag], "text": "×", "size": 13,
                       "color": COL_MARK, "va": "center", "ha": "center"})
    unstable = [r for r in poles if abs(r) >= 1.0]
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "polezero"),
        "xlim": [-span, span], "ylim": [-span, span], "aspect": "equal",
        "xlabel": "Re", "ylabel": "Im", "legend": bool(zeros and poles), "series": series,
    }]
    notes = ["单位圆内为离散稳定域；×=极点、○=零点"]
    if unstable:
        notes.append("有极点在单位圆外/上（|p|≥1）：系统不稳定，冲激响应不收敛")
    notes += _notes_for(panel, "polezero")
    return {"axes": axes, "title": panel.get("title_override"), "note": notes}


def _preset_smith(panel):
    """Smith 圆图：等电阻/等电抗圆族 + 归一化阻抗点（Γ=(z−1)/(z+1)，纯数据展开）。"""
    r_lines = [float(v) for v in (panel.get("r_lines") or [0.2, 0.5, 1.0, 2.0, 5.0])]
    x_lines = [float(v) for v in (panel.get("x_lines") or [0.5, 1.0, 2.0, -0.5, -1.0, -2.0])]
    points_raw = panel.get("points") or []
    series = []
    # |Γ|=1 边界（r=0 的等电阻圆：圆心 0 半径 1）
    series.append({"kind": "circle", "center": [0.0, 0.0], "r": 1.0,
                   "color": COL_AXIS, "width": 1.4, "label": None})
    # B22-D3c：补实轴/虚轴与 Re/Im 轴名（经典 Smith 圆图样式；基线完全没有轴名）。
    # 轴名收在窗口内（ha=right 尾端对齐 1.08），否则会顶破 tight 裁剪的右缘（margin_r<5%）。
    series.append({"kind": "line", "x": [-1.02, 1.06], "y": [0.0, 0.0],
                   "color": COL_AXIS, "width": 0.8, "label": None})
    series.append({"kind": "line", "x": [0.0, 0.0], "y": [-1.02, 1.02],
                   "color": COL_AXIS, "width": 0.8, "label": None})
    series.append({"kind": "text", "xy": [1.08, 0.05], "text": "Re", "size": 10,
                   "color": COL_AXIS, "ha": "right", "va": "bottom"})
    series.append({"kind": "text", "xy": [0.0, 1.10], "text": "Im", "size": 10,
                   "color": COL_AXIS, "ha": "center", "va": "bottom"})
    for r in r_lines:
        center_r = r / (1.0 + r)
        radius = 1.0 / (1.0 + r)
        series.append({"kind": "circle", "center": [center_r, 0.0], "r": radius,
                       "color": COL_MUTED, "width": 0.9, "label": None})
        # B22-D3c：r 标签移到圆与实轴的左交点——原来全堆在右半实轴上，
        # 墨点重心被拽到 cx=0.71；左交点把墨量摊回左半，顺带可读性更好
        # B23-N1：再往左让 8pt、抬到实轴上方 8pt，避开圆周边界与电抗弧
        # （原来白底正好骑在弧线上，实测 r=5 ratio 最高 0.092 / gap 0.89px）
        series.append({"kind": "annotate", "xy": [center_r - radius, -0.02], "text": "r=%g" % r,
                       "xytext": [-8.0, 8.0], "size": 7, "color": COL_MUTED,
                       "ha": "right", "va": "bottom", "arrow": False})
    for x in x_lines:
        # 等电抗圆：圆心 (1, 1/x)、半径 1/|x|，只取单位圆内的弧（r 从 1e-3 到 1e3 采样）
        pts = []
        for i in range(121):
            r = 10.0 ** (-3.0 + 6.0 * i / 120.0)
            g = complex(r, x)
            gamma = (g - 1.0) / (g + 1.0)
            if abs(gamma) <= 1.0:
                pts.append((gamma.real, gamma.imag))
        if len(pts) > 1:
            series.append({"kind": "line", "x": [p[0] for p in pts], "y": [p[1] for p in pts],
                           "color": COL_MUTED, "width": 0.9, "label": None,
                           "dash": True})
    labeled_points = []
    for item in points_raw:
        if isinstance(item, dict):
            z = _complex_of_m3(item.get("z", 0))
            label = item.get("label")
        else:
            z = _complex_of_m3(item)
            label = None
        gamma = (z - 1.0) / (z + 1.0) if z != 1 else complex(0, 0)
        labeled_points.append({"z_re": z.real, "z_im": z.imag,
                               "gamma": {"re": round(gamma.real, 6), "im": round(gamma.imag, 6),
                                         "mag": round(abs(gamma), 6)}})
        series.append({"kind": "scatter", "x": [gamma.real], "y": [gamma.imag],
                       "color": COL_MARK, "size": 6, "label": label or None})
        if label:
            series.append({"kind": "text", "xy": [gamma.real, gamma.imag], "text": label,
                           "size": 9, "color": COL_MARK})
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "smith"),
        # B22-D3c：窗口左右不对称——等电抗弧与等电阻圆全部相切于 Γ=+1（右端），
        # 墨点重心天然偏右约 0.28 个数据单位；右侧多留 0.28 让|Γ|=1 圆在画布居中、
        # 四边留白 ≥5%（对称窗口实测 cx=0.61 超门，基线更是 0.71）。
        # B23-N3：窗口从 2.72 收到 2.43（左缘再让到 -1.10，把左侧墨点留白抬到 ≥5%）、
        # 画布从 1250×1150 收到 1120×1140：span_w 0.697→0.834、span_h 0.709→0.787、
        # cx 0.559→0.542（阈值不动）。
        "xlim": [-1.10, 1.33], "ylim": [-1.17, 1.17], "aspect": "equal",
        "axis_off": True, "legend": bool(points_raw), "series": series,
    }]
    notes = ["归一化阻抗 z=Z/Z0；Γ=(z−1)/(z+1)；圆图右端开路、左端短路、圆心匹配（z=1）"]
    notes += _notes_for(panel, "smith")
    out = {"axes": axes, "title": panel.get("title_override"), "note": notes,
           "width": 1120, "height": 1140}
    if labeled_points:
        out["points"] = labeled_points
    return out


def _preset_timing(panel):
    """数字时序波形：signals=[{name, waves:"0101"...}]，step 为每位宽度（可选 regions 标窗）。"""
    signals = panel.get("signals")
    if not isinstance(signals, list) or not signals:
        raise ValueError("timing 需要 signals（非空数组，每项 {name, waves:\"0101\"}）")
    step = float(panel.get("step") or 1.0)
    if step <= 0:
        raise ValueError("step 必须 > 0（每位宽度，单位与横轴一致）")
    rows = len(signals)
    series = []
    span_bits = max(len(str(item.get("waves") or "")) for item in signals)
    span_seen = []   # v1.5-A3：逐信号记录实际画出的末端 x，回查与 waves 长度一致
    for idx, item in enumerate(signals):
        name = str(item.get("name") or ("sig%d" % idx))
        waves = str(item.get("waves") or "")
        if not waves or any(ch not in "01" for ch in waves):
            raise ValueError("signals[%d]（%s）的 waves 只能是 0/1 字符串，收到 %r"
                             % (idx, name, item.get("waves")))
        base = float(rows - 1 - idx)
        xs, ys = [], []
        for k, ch in enumerate(waves):
            level = base + (0.62 if ch == "1" else 0.0)
            xs += [k * step, (k + 1) * step]
            ys += [level, level]
        series.append({"kind": "line", "x": xs, "y": ys, "color": COL_CURVE,
                       "width": 1.8, "label": None})
        span_seen.append(xs[-1] if xs else 0.0)
        # 信号名画在波形左侧（figure.py 的 yticks 只收数值，名字用 text 系列）
        series.append({"kind": "text", "xy": [-step * 0.28, base + 0.31], "text": name,
                       "size": 10, "color": COL_AXIS, "ha": "right", "va": "center"})
    regions = panel.get("regions") or []
    for reg in regions:
        if not isinstance(reg, dict) or "from" not in reg or "to" not in reg:
            raise ValueError("regions 每项要 {\"from\":x,\"to\":x,label?}")
        series.append({"kind": "line", "x": [float(reg["from"]), float(reg["from"])],
                       "y": [-0.4, rows - 0.4], "color": COL_MARK, "width": 1.0,
                       "dash": True, "label": None})
        series.append({"kind": "line", "x": [float(reg["to"]), float(reg["to"])],
                       "y": [-0.4, rows - 0.4], "color": COL_MARK, "width": 1.0,
                       "dash": True, "label": None})
        if reg.get("label"):
            series.append({"kind": "text", "xy": [(float(reg["from"]) + float(reg["to"])) / 2.0,
                                                  rows - 0.2],
                           "text": str(reg["label"]), "size": 8, "color": COL_MARK})
    axes = [{
        "type": "cartesian", "title": _title_of(panel, "timing"),
        "xlim": [-step * 2.2, span_bits * step + step * 0.3],
        "ylim": [-0.5, rows + 0.1],
        "yticks": [],
        "xlabel": "t (ms)" if panel.get("unit_ms") else "t",
        "series": series,
    }]
    notes = ["每位宽度 step=%.4g；信号名标在波形左侧（高电平=1、低电平=0）" % step]
    notes += _notes_for(panel, "timing")
    # v1.5-A3：checks——绘图跨度与数据一致（防"画出来的比数据短/长"的静默失真）、
    # regions 区间不越界（越界的窗没有物理意义，原先会被悄悄画出界外）。
    span_total = span_bits * step
    bad_regions = [(float(reg["from"]), float(reg["to"])) for reg in regions
                   if not (0.0 <= float(reg["from"]) <= float(reg["to"]) <= span_total + 1e-9)]
    timing_checks = [
        {"name": "timing 波形绘制跨度与 waves 长度一致",
         "pass": bool(span_seen) and all(
             abs(seen - len(str(item.get("waves") or "")) * step) <= 1e-9
             for seen, item in zip(span_seen, signals)),
         "note": "逐信号核对绘图末端 x = len(waves)×step（总跨 %g）" % span_total},
        {"name": "timing regions 区间不越界",
         "pass": not bad_regions,
         "note": ("越界 region（from,to）：%s（允许 0~%g）"
                  % (", ".join("(%g, %g)" % rc for rc in bad_regions[:3]), span_total))
         if bad_regions else "%d 个 region 全在 0~%g 内" % (len(regions), span_total)},
    ]
    return {"axes": axes, "title": panel.get("title_override"), "note": notes,
            "checks": timing_checks}



def _preset_family(panel, kind):
    """I-V 曲线族通用渲染（P0-2 四预设共用）：curves=[{label, x, y}, ...]。

    数据来自 semi_analyze op=mos_iv / bjt_iv / diode_iv 的 curves 字段（原样喂入），
    也可以手工给任意族曲线。学科差异只体现在轴标签默认值——遵守"学科差异是数据"铁律。
    """
    curves = panel.get("curves")
    if not isinstance(curves, list) or not curves:
        raise ValueError("preset=%s 需要 curves（非空数组，每条含 label/x/y 等长数组）" % kind)
    series = []
    for idx, curve in enumerate(curves):
        if not isinstance(curve, dict):
            raise ValueError("curves[%d] 要是对象（label/x/y）" % idx)
        xs = curve.get("x")
        ys = curve.get("y")
        if (not isinstance(xs, list) or not isinstance(ys, list) or not xs
                or len(xs) != len(ys)):
            raise ValueError("curves[%d] 的 x/y 要是等长非空数组" % idx)
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in list(xs) + list(ys)):
            raise ValueError("curves[%d] 的 x/y 必须是数字" % idx)
        series.append({"kind": "line", "x": [float(v) for v in xs],
                       "y": [float(v) for v in ys],
                       "label": str(curve.get("label") or "曲线%d" % (idx + 1)),
                       "width": 1.8})
    defaults = {
        "mos_output": ("Vds (V)", "Id (A)", "MOS 输出特性族（Vgs 参数族）"),
        "mos_transfer": ("Vgs (V)", "Id (A)", "MOS 转移特性（含亚阈区）"),
        "bjt_output": ("Vce (V)", "Ic (A)", "BJT 输出特性族（Ib 参数族）"),
        "diode_iv": ("Vd (V)", "I (A)", "二极管 I-V 特性（肖克利方程）"),
    }
    xlabel, ylabel, _title = defaults[kind]
    axes = [{
        "type": "cartesian", "title": _title_of(panel, kind),
        "xlabel": panel.get("xlabel") or xlabel,
        "ylabel": panel.get("ylabel") or ylabel,
        "legend": bool(panel.get("legend", len(series) > 1)),
        "series": series,
    }]
    notes = ["曲线来自 semi_analyze（curves 原样透传）；标签在图例中（%d 条）" % len(series)]
    notes += _notes_for(panel, kind)
    return {"axes": axes, "title": panel.get("title_override"), "note": notes,
            "curves": len(series)}


def _preset_constellation(panel):
    """星座图：scheme 或直接给 points[{i,q}]。

    v1.5-A4：等比例（IQ 平面必须正方形）、判决边界画上（I/Q 轴 + 16QAM 的 3 条
    电平判决线）、点径放大、可选比特标注（label_bits，映射声明式写在注里）。
    v1.5-A3：checks——点数 = 2^bits、PSK 等幅 / 16QAM 方形栅格、点不重合。
    """
    scheme = str(panel.get("scheme") or "").strip().lower()
    if scheme:
        if scheme == "bpsk":
            pts = [(-1.0, 0.0), (1.0, 0.0)]
        elif scheme == "qpsk":
            s = 1.0 / math.sqrt(2.0)
            pts = [(-s, -s), (-s, s), (s, -s), (s, s)]
        elif scheme == "16qam":
            pts = [(a / math.sqrt(10.0), b / math.sqrt(10.0))
                   for a in (-3.0, -1.0, 1.0, 3.0) for b in (-3.0, -1.0, 1.0, 3.0)]
        else:
            raise ValueError("scheme 只支持 bpsk/qpsk/16qam（或直接给 points）")
    else:
        raw = panel.get("points")
        if not isinstance(raw, list) or not raw:
            raise ValueError("constellation 需要 scheme 或 points（[{i,q}]）")
        pts = []
        for item in raw:
            if isinstance(item, dict):
                pts.append((float(item.get("i", 0.0)), float(item.get("q", 0.0))))
            elif isinstance(item, (list, tuple)) and len(item) == 2:
                pts.append((float(item[0]), float(item[1])))
            else:
                raise ValueError("points 元素要写 {i,q} 或 [i,q]")
    dmin = min(math.hypot(pts[i][0] - pts[j][0], pts[i][1] - pts[j][1])
               for i in range(len(pts)) for j in range(i + 1, len(pts))) if len(pts) > 1 else None
    span = max([1.2] + [1.25 * max(abs(i), abs(q)) for i, q in pts])
    series = [
        {"kind": "line", "x": [-span, span], "y": [0, 0], "color": COL_AXIS, "width": 1.0,
         "label": None},
        {"kind": "line", "x": [0, 0], "y": [-span, span], "color": COL_AXIS, "width": 1.0,
         "label": None},
        # A4：点径放大——size 是 mpl 的面积 pt²，8 → 60 才看得清（Pillow 后端按
        # sqrt(size) 折算半径，见 figure.py 的 scatter 分支）
        {"kind": "scatter", "x": [i for i, _ in pts], "y": [q for _, q in pts],
         "color": COL_MARK, "size": 60, "label": "星座点"},
    ]
    # A4：判决边界画出来——I/Q 轴本就是 bpsk/qpsk 的判决线；16QAM 再补 3 条电平
    # 判决线（±2/√10 与 0，两个方向共 6 条虚线）。
    if scheme == "16qam":
        for level in (-2.0 / math.sqrt(10.0), 0.0, 2.0 / math.sqrt(10.0)):
            series.append({"kind": "vline", "x": level, "color": "#8ea4b8", "width": 0.9,
                           "style": (0, (4, 3)), "label": None})
            series.append({"kind": "hline", "y": level, "color": "#8ea4b8", "width": 0.9,
                           "style": (0, (4, 3)), "label": None})
    for idx, (i, q) in enumerate(pts):
        series.append({"kind": "text", "xy": [i, q + span * 0.05], "text": "s%d" % idx,
                       "size": 8, "color": COL_AXIS, "va": "bottom"})
    # A4：比特标注（可选开关）——映射**声明式**写进注里，不自创调制映射。
    label_bits = bool(panel.get("label_bits"))
    bit_notes = []

    def _qam_level(v):
        for level, code in ((-3.0, "00"), (-1.0, "01"), (1.0, "11"), (3.0, "10")):
            if abs(v * math.sqrt(10.0) - level) < 1e-6:
                return code
        return None

    if label_bits and scheme:
        for idx, (i, q) in enumerate(pts):
            if scheme == "bpsk":
                bits = "0" if i > 0 else "1"
            elif scheme == "qpsk":
                bits = ("00" if i > 0 and q > 0 else "01" if i < 0 and q > 0
                        else "11" if i < 0 and q < 0 else "10")
            else:  # 16qam：I 两位 + Q 两位，各轴 Gray
                ib, qb = _qam_level(i), _qam_level(q)
                bits = (ib + qb) if (ib and qb) else None
            if bits:
                series.append({"kind": "text", "xy": [i, q - span * 0.05], "text": bits,
                               "size": 7.5, "color": "#546e7a", "va": "top"})
        if scheme == "bpsk":
            bit_notes.append("比特标注映射（声明）：BPSK +1→0、−1→1")
        elif scheme == "qpsk":
            bit_notes.append("比特标注映射（声明）：QPSK Gray，第一象限 00、逆时针 01/11/10")
        else:
            bit_notes.append("比特标注映射（声明）：16QAM 每轴 Gray（−3→00、−1→01、+1→11、+3→10），标签 = I 两位 + Q 两位")
    elif label_bits:
        bit_notes.append("自定义 points 没有比特映射约定，label_bits 仅对 scheme 生效")
    axes = [{"type": "cartesian", "title": _title_of(panel, "constellation"),
             "xlim": [-span, span], "ylim": [-span, span], "aspect": "equal",
             "xlabel": "I", "ylabel": "Q", "series": series}]
    notes = ["判决边界：I/Q 轴（硬判决到最近星座点）"
             + ("；虚线为 16QAM 电平判决线（±2/√10 与 0）" if scheme == "16qam" else "")]
    if dmin is not None:
        notes.append("最小欧氏距离 d_min=%.4g（归一化 Es=1）" % dmin)
    notes += bit_notes
    notes += _notes_for(panel, "constellation")
    cons_checks = []
    bits_of = {"bpsk": 1, "qpsk": 2, "16qam": 4}.get(scheme)
    if bits_of is not None:
        cons_checks.append({"name": "constellation 星座点数 = 2^%d" % bits_of,
                            "pass": len(pts) == (1 << bits_of),
                            "note": "实际 %d 点，期望 %d" % (len(pts), 1 << bits_of)})
    if scheme in ("bpsk", "qpsk"):
        mods = [math.hypot(i, q) for i, q in pts]
        spread = max(mods) - min(mods)
        cons_checks.append({"name": "constellation 等幅（PSK 恒模）",
                            "pass": spread <= 1e-9 * max(mods),
                            "note": "模长 %s~%s（极差 %.2g）" % (fmt(min(mods)), fmt(max(mods)), spread)})
    elif scheme == "16qam":
        levels_i = sorted({round(i * math.sqrt(10.0), 6) for i, _ in pts})
        levels_q = sorted({round(q * math.sqrt(10.0), 6) for _, q in pts})
        grid_ok = (levels_i == [-3.0, -1.0, 1.0, 3.0] and levels_q == [-3.0, -1.0, 1.0, 3.0]
                   and len(set(pts)) == 16)
        cons_checks.append({"name": "constellation 16QAM 方形栅格（I/Q 电平 ±1/±3，Es=1 归一）",
                            "pass": grid_ok,
                            "note": "QAM 非等幅——等幅校验不适用，改为校验栅格电平与归一化（I 电平 %s）" % levels_i})
    if dmin is not None:
        cons_checks.append({"name": "constellation 星座点互不重合（d_min>0）",
                            "pass": dmin > 1e-12, "note": "d_min=%.4g" % dmin})
    return {"axes": axes, "title": panel.get("title_override"), "note": notes,
            "checks": cons_checks}


def _preset_eye(panel):
    """眼图：bits + sps（每符号采样点）→ 2 符号窗叠加；也可直接给 traces。"""
    traces = panel.get("traces")
    if traces is None:
        bits = panel.get("bits")
        sps = int(panel.get("sps") or 8)
        if not isinstance(bits, list) or not bits or sps < 2:
            raise ValueError("eye 需要 bits（0/1 数组）+ sps≥2，或直接给 traces（[[...]]）")
        if any(b not in (0, 1) for b in bits):
            raise ValueError("bits 只能含 0/1")
        samples = []
        for bit in bits:
            samples.extend([float(bit)] * sps)
        window = 2 * sps
        traces = [samples[i:i + window] for i in range(0, len(samples) - window + 1, sps)]
    traces = [[float(v) for v in trace] for trace in traces if isinstance(trace, (list, tuple))]
    if not traces or not traces[0]:
        raise ValueError("eye 的 traces 不能为空")
    series = []
    for trace in traces[:80]:
        series.append({"kind": "line", "x": list(range(len(trace))), "y": trace,
                       "color": COL_CURVE, "width": 1.0, "label": None})
    axes = [{"type": "cartesian", "title": _title_of(panel, "eye"),
             "xlabel": "采样点", "ylabel": "幅度", "series": series}]
    notes = ["眼图：多段 2 符号窗叠加；张开度越小说明 ISI/噪声越大"]
    notes += _notes_for(panel, "eye")
    return {"axes": axes, "title": panel.get("title_override"), "note": notes}


def _preset_ber_curve(panel):
    """BER 曲线：eb_n0_db + pe（线性误码率）→ 半对数轴。"""
    ebn0 = panel.get("eb_n0_db")
    pe = panel.get("pe")
    if not isinstance(ebn0, list) or not isinstance(pe, list) or len(ebn0) != len(pe):
        raise ValueError("ber_curve 需要等长的 eb_n0_db 与 pe（线性误码率）")
    ebn0 = [float(v) for v in ebn0]
    pe = [max(float(v), 1e-18) for v in pe]
    series = [{"kind": "line", "x": ebn0, "y": pe, "color": COL_CURVE,
               "width": 2.0, "label": "理论 BER", "marker": "o"}]
    meas = panel.get("pe_meas")
    if isinstance(meas, list) and len(meas) == len(ebn0):
        series.append({"kind": "scatter", "x": ebn0,
                       "y": [max(float(v), 1e-18) for v in meas],
                       "color": COL_MARK, "size": 5, "label": "实测 BER"})
    axes = [{"type": "logy", "title": _title_of(panel, "ber_curve"),
             "xlabel": "Eb/N0 (dB)", "ylabel": "BER", "series": series}]
    notes = ["半对数纵轴（logy）；理论曲线与实测点叠加对比"]
    notes += _notes_for(panel, "ber_curve")
    return {"axes": axes, "title": panel.get("title_override"), "note": notes}


PRESETS = {
    "axial": lambda panel: _preset_stepped(panel, "axial"),
    "shear": lambda panel: _preset_stepped(panel, "shear"),
    "torque": lambda panel: _preset_stepped(panel, "torque"),
    "moment": lambda panel: _preset_curve(panel, "moment"),
    "deflection": lambda panel: _preset_curve(panel, "deflection"),
    "stress": lambda panel: _preset_stress(panel, "stress"),
    "mohr": lambda panel: _preset_mohr(panel, "mohr"),
    "bode": _preset_bode,
    "truth_table": _preset_truth_table,
    "kmap": _preset_kmap,
    "spectrum": _preset_spectrum,
    "polezero": _preset_polezero,
    "smith": _preset_smith,
    "timing": _preset_timing,
    "mos_output": lambda panel: _preset_family(panel, "mos_output"),
    "mos_transfer": lambda panel: _preset_family(panel, "mos_transfer"),
    "bjt_output": lambda panel: _preset_family(panel, "bjt_output"),
    "diode_iv": lambda panel: _preset_family(panel, "diode_iv"),
    "constellation": _preset_constellation,
    "eye": _preset_eye,
    "ber_curve": _preset_ber_curve,
}

PRESET_NAMES = sorted(PRESETS)

# 预设自己管理轴名与配色时，这些键不必再传给渲染层
_CONSUMED_KEYS = (
    "preset", "segments", "points", "dist", "marks", "unit", "symbol", "abs_labels",
    "conventions", "footnotes", "sigma_x", "sigma_y", "tau_xy", "neutral_axis",
    "show_extremum", "fill", "x_label", "y_label", "title_override",
    "num", "den", "wmin", "wmax", "poles", "zeros",
    "inputs", "outputs", "minterms", "dontcares", "groups", "expression", "vars",
    "freqs", "mags", "mags_db", "db_floor", "window",
    "r_lines", "x_lines", "points",
    "signals", "step", "regions", "unit_ms",
    "bits", "sps", "traces", "eb_n0_db", "pe", "pe_meas", "scheme", "label_bits",

    "curves", "legend",)


def expand(panel):
    """把一个带 preset 的 panel 展开成标准 axes 列表 + 附加信息。

    @param panel - 含 `preset` 的字典（顶层 spec 或 `panels` 里的一项）。
    @returns `{"axes": [...], "title": ..., "note": [...], "preset": name}`。
    @throws ValueError 预设名未知或必需数据缺失时给出可读原因。
    """
    preset = panel.get("preset")
    if preset not in PRESETS:
        raise ValueError("未知 preset=%r（可用：%s）" % (preset, "/".join(PRESET_NAMES)))
    built = PRESETS[preset](panel)
    axes = built.get("axes") or []
    # 调用方显式给的通用字段（slot / xlim / ylim / hide_xticklabels / xlabel…）优先级最高
    passthrough = {key: panel[key] for key in ("slot", "hide_xticklabels", "sharex") if key in panel}
    for index, axis in enumerate(axes):
        if index == 0:
            axis.update(passthrough)
        if panel.get("xlim") and panel.get("xlim") != axis.get("xlim"):
            axis["xlim"] = panel["xlim"]
        if panel.get("ylim"):
            axis["ylim"] = panel["ylim"]
        if panel.get("title") and index == 0:
            axis["title"] = panel["title"]
    result = {
        "axes": axes,
        # 调用方显式写 main_title 就该赢过预设自带的默认标题，
        # 否则"我明明指定了标题，出来的却是别的话"（实测踩到过）
        "title": panel.get("main_title") or built.get("title"),
        "note": built.get("note") or [],
        "preset": preset,
    }
    # 预设附带的额外数据（如 smith 的 points 换算结果）原样透传，供调用方复核
    for key, value in built.items():
        if key not in result:
            result[key] = value
    return result


def consumed_keys():
    """预设已经处理掉的字段（避免渲染层再当成未知字段）。"""
    return _CONSUMED_KEYS