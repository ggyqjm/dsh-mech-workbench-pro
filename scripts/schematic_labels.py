# -*- coding: utf-8 -*-
"""B20 唯一标签决策层：mpl 与 tikz 共用同一套标签放置，两个后端只渲染。

病史（为什么必须单层）：D2（引线/本体两套几何）→ B16（器件边单一真相源
做了一半，标注层没跟上）→ B19-4（tikz 自带 l=/a= 语义）→ 本模块把最后
一个分叉点焊死。mpl 原有的 _place_label/_label_score 与 tikz 的
_tier3_candidates/ctx.score 全部废弃，评分唯一实现在这里
（B19-5 验收过的 ctx.score 口径：1.0×导线距 + 2.0×结点距 + 1.5×已置
标签距，0.12 保守边距；硬伤 = 压点 <0.10 / 压线 <0.06 / 盒相交）。

坐标系：引擎坐标（行号向下，与 schematic_grid.embed 一致）。两个后端
各自做唯一一次刚性翻转渲染（mpl Y(row)、tikz to_tikz），翻转不进入
决策。Label.pos = 文本中心（引擎坐标）——与字宽测量无关，两后端在同一
数据坐标画同一中心，parity 才可能 <0.02 格。

构造约束（§4D：R25/R26/R27 靠构造为 0，阈值一个字不改）：
  R25  标注中心距所属两端件本体中心 ≤1.4 格（硬伤约束）
  R26  评分的 0.12 保守边距 + 压线硬伤（<0.06）覆盖 lint 的 0.12 内部点判据
  R27  最近/次近两端件本体中心距差 <0.6 格 → 硬伤（与 lint 同口径：
       body 集合 = 两端件；块在 block_rects，不参与）
  R13  候选盒不得与其它本体/块矩形相交（硬伤）
  frame 几何包络 +0.35 格之外 → 硬伤（防画布裁切；tikz standalone 虽
       不裁切，两后端计划必须一致）

faults（仅测试注入用，MUT-V1..V4 的机制）：{owner: code}
  "nodes"       该 owner 的位号不发射（gate E-2 位号缺失红的靶子）
  "rot45"       该 owner 的位号带 rotate=45（label-rotated 的靶子）
  "face:right"  强制候选面（label-on-dot / label-label-overlap 的靶子）
两后端把 faults 原样传入 place_labels，渲染 rotate 字段；不许自造注入。
"""
import math
import os
import re
import sys

_DEBUG_PICK = os.environ.get("B20_DEBUG_PICK")   # 临时：pick 轨迹（调试用）

EPS = 1e-6
GAP = 0.28            # 候选面内缘距本体边（B19-4 口径；B21-5 由 0.15 上调至
                      # 0.28：配合 _FS_CM 上调，保证块名标签盒外缘距矩形块
                      # 可见边框 ≥ BORDER_BAND(0.4px)，不触发 label-on-border）
_FS_CM = 0.35         # 10pt 文本全高（格）——v1.7.4 按新渲染产物实测校准
                      # （G25 等 9cm 产物的 PDF 行盒高 ≈9.8pt/28.6 = 0.343）；
                      # 旧 0.42 高估，above/below 盒比渲染实际占位更高。
_CHAR_W = 0.16        # digit 宽（格，10pt）——467 标签实测拟合（见 _W_REL）
_WIDE_W = 0.30        # 兼容保留（Ω/μ 已入 _W_REL 表，不再单独使用）
# v1.7.3 T1（Route B）：稠密图 8pt 标签的字宽/字高估计同步下调。
# v1.7.4 实测再校准：8pt 全高 ≈8.3pt/29.5 = 0.281 格（旧 0.32 高估 14%），
# digit 宽 ≈0.148 格（旧 0.16 高估 8%；旧模型的 '10 kΩ' 估 0.92 vs
# 实测 0.72 宽 28%，是稠密图候选面被误封锁的根因）。
_DENSE_PT = 8.0
_DENSE_FS_CM = 0.28
_DENSE_CHAR_W = 0.15
_DENSE_WIDE_W = 0.20
_DENSE_GAP = 0.26
R25_MAX = 1.4         # 标注中心-所属本体中心 上限（格）
R27_MARGIN = 0.6      # 最近/次近本体中心距差下限（格）
FRAME_PAD = 0.35      # 几何包络外保留带

_UNIT_TEX = {"R": "\\Omega", "C": "F", "L": "H",
             "V": "V", "VAC": "V", "I": "A"}
_VALUE_TYPES = set(_UNIT_TEX)
_PORTS_SUB = ("in", "out", "ref", "bias")   # 端口语义名 → V_{mathrm} 下标式


# ---------------------------------------------------------------------------
# v1.7.4：逐字符宽度模型（estimate = render）。
# 旧模型（0.15/0.16 平坦字宽 + Ωμ 宽字符）与渲染实测差到不可用：
#   - 8pt 档宽 28%（'10 kΩ' 估 0.92 vs 实测 0.72）——稠密图候选面被
#     大面积误封锁，兜底被迫选更差面（G20/G19 的残余压线共同根因）；
#   - 10pt 对 '−'/'m' 类低估 40%（'−100 mV' 估 0.98 vs 实测 1.38，
#     G4）——渲染盒外扩压线。
# 新模型：按 467 个渲染标签实测最小二乘拟合的相对宽度表（相对 digit
# 宽），TeX 感知（_{下标} ×0.62、\, 细空隙 ×0.86、\mathrm/\Omega 解包）。
# 拟合残差：8pt mean 0.015 格 / 10pt mean 0.029 格（≈0.4/0.8px）。
_W_REL = {"digit": 1.00, "upper": 1.24, "lower": 0.85, "Ω": 1.73,
          "μ": 1.30, "−": 1.80, ".": 0.60, " ": 1.00, "m": 1.58,
          "w": 1.58, "W": 1.87, "M": 1.58}
_SUB_F = 0.70      # 下标字符渲染宽度折算
_SUBOFF_F = 0.55   # 下标组偏移（每组一次；8pt 'R₂ₐ' 实测 0.534 格校准）
_THIN_F = 1.00     # \, 细空隙（PDF 行盒里表现为一个空格宽）


def _tex_chars(tex):
    """TeX 标签 → [(kind, ch)]；kind ∈ main / sub / thin。"""
    s = str(tex).strip()
    if s.startswith("$") and s.endswith("$") and len(s) >= 2:
        s = s[1:-1]
    out = []
    i = 0
    while i < len(s):
        if s.startswith("\\,", i):
            out.append(("thin", " "))
            i += 2
            continue
        if s.startswith("\\mathrm{", i):
            j = s.index("}", i)
            # v1.7.4：递归解内容——\mathrm{\mu F} 里还有 \mu 命令，取裸字符
            # 会把 '\','m','u' 当独立字宽（'10 µF' 少算 0.21 格，G25 的
            # C1.val 估计盒偏窄压线实测）。
            for _k, ch in _tex_chars(s[i + 8:j]):
                out.append(("main", ch))
            i = j + 1
            continue
        if s.startswith("\\Omega", i):
            out.append(("main", "Ω"))
            i += 6
            continue
        if s.startswith("\\mu ", i):
            out.append(("main", "μ"))
            i += 4
            continue
        if s.startswith("\\", i):
            m = re.match(r"\\[A-Za-z]+", s[i:])
            i += m.end() if m else 1
            continue
        if s[i] == "_" and i + 1 < len(s) and s[i + 1] == "{":
            j = i + 2
            depth = 1
            while j < len(s) and depth:
                if s[j] == "{":
                    depth += 1
                elif s[j] == "}":
                    depth -= 1
                j += 1
            # v1.7.4：下标组偏移（subscript 组的左 bearing/悬挂）——PDF 行盒
            # 实测每组比主行字形链宽 ~0.3×digit（'V in1' 估 9.4pt vs 实测
            # 11.7pt），按组计一次。
            out.append(("suboff", ""))
            for _k, ch in _tex_chars(s[i + 2:j - 1]):
                out.append(("sub", ch))
            i = j
            continue
        if s[i] == "_":
            if i + 1 < len(s):
                out.append(("sub", s[i + 1]))
            i += 2
            continue
        if s[i] in "{}":
            i += 1
            continue
        out.append(("main", s[i]))
        i += 1
    return out


# ---------------------------------------------------------------------------
# 文本格式化（唯一实现；两个后端画同一字符串）
# ---------------------------------------------------------------------------
def des_tex(name):
    """位号 → TeX（R1→R_{1}，RC→R_{C}，VCC/Q1 同规则；B19-5 口径原样搬入）。"""
    s = str(name)
    m = re.match(r"^([A-Za-z]+)(\d+)$", s)
    if m:
        return "$%s_{%s}$" % (m.group(1), m.group(2))
    m2 = re.match(r"^([A-Za-z]+)$", s)
    if m2:
        prefix = m2.group(1)
        if prefix in ("GND",):
            return "$\\mathrm{GND}$"
        if prefix in ("VCC", "VDD", "VEE", "VSS", "Vin", "Vout", "VREF"):
            return "$%s$" % prefix
        if len(prefix) >= 2 and prefix[0] in "RCLVIDQM":
            return "$%s_{%s}$" % (prefix[0], prefix[1:])
        return "$%s$" % prefix
    return "$%s$" % s


def val_tex(value, etype):
    r"""值+单位 → TeX（SI 词头进 \mathrm；希腊字母放 \mathrm 外，两个
    渲染器同文：LaTeX 与 mpl mathtext 都把 \Omega/\mu 渲染为正体）。"""
    if value is None:
        return None
    if isinstance(value, str):
        # B21-3：G/E/F 等无量纲类型的值保持原始 SI 串（如 '38.5m'）——
        # 原样直立排版，不猜单位（数值来自 spec，如实呈现）。
        s = value.strip()
        return "$\\mathrm{%s}$" % s if s else None
    unit = _UNIT_TEX.get(str(etype), "")
    av = abs(value)
    if av >= 1e6:
        prefix, scale = "M", 1e6
    elif av >= 1e3:
        prefix, scale = "k", 1e3
    elif av >= 1:
        prefix, scale = "", 1.0
    elif av >= 1e-3:
        prefix, scale = "m", 1e-3
    elif av >= 1e-6:
        prefix, scale = "\\mu ", 1e-6
    elif av >= 1e-9:
        prefix, scale = "n", 1e-9
    else:
        prefix, scale = "", 1.0
    scaled = value / scale
    num = "%d" % int(scaled) if scaled == int(scaled) else "%g" % scaled
    if unit.endswith("\\Omega"):
        unit_tex = "\\mathrm{%s%s}\\Omega" % (prefix, unit[:-len("\\Omega")])
    elif unit:
        unit_tex = "\\mathrm{%s%s}" % (prefix, unit)
    else:
        unit_tex = prefix
    body = "%s\\,%s" % (num, unit_tex) if unit_tex else num
    return "$%s$" % body


def port_tex(name):
    r"""端口名 → TeX。Vin/Vout 语义名 → $V_{\mathrm{in}}$ 下标式（§4B）；
    raw TeX（$ 开头）原样透传；其余（D0/CLK/Xi/Y）→ 正体。"""
    s = str(name)
    if s.startswith("$"):
        return s
    m = re.fullmatch(r"[Vv](%s)" % "|".join(_PORTS_SUB), s)
    if m:
        return "$V_{\\mathrm{%s}}$" % m.group(1)
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", s):
        return "$\\mathrm{%s}$" % s
    return None


def vis_text(tex):
    """TeX 标签 → 可见串（parity/owner 匹配、rebased-diff 用）。"""
    s = (tex or "").replace("$", "")
    s = s.replace("\\mathrm{", "").replace("}", "")
    s = s.replace("\\Omega", "Ω").replace("\\mu ", "μ").replace("\\,", "")
    s = s.replace("_{", "").replace("}", "")
    return s


def label_width(text, char_w=None, wide_w=None):
    """估标签盒宽（格）——共享字宽模型，两后端同一估计。

    v1.7.4：逐字符宽度表（见 _W_REL 注释——467 个渲染标签实测拟合，
    TeX 感知下标/细空隙）；估宽≈真宽（mean err ≤0.03 格），硬伤判定
    才等于真实碰撞判定。char_w = digit 宽（8pt 档 0.15 / 10pt 档 0.16，
    由 _label_metrics 传入）；wide_w 参数保留兼容、不再使用（Ω/μ 在
    表内）。
    """
    char_w = _CHAR_W if char_w is None else char_w
    w = 0.10 * char_w
    for kind, ch in _tex_chars(text):
        if kind == "thin":
            w += _THIN_F * char_w
            continue
        if kind == "suboff":
            w += _SUBOFF_F * char_w
            continue
        f = _W_REL.get(ch)
        if f is None:
            if ch.isdigit():
                f = _W_REL["digit"]
            elif ch.isupper():
                f = _W_REL["upper"]
            elif ch.islower():
                f = _W_REL["lower"]
            else:
                f = 1.30
        w += f * char_w * (_SUB_F if kind == "sub" else 1.0)
    return w


def _label_metrics(spec):
    """按 spec.label_pt 取 (平均字宽, 宽字符宽, 文本全高)；10pt 为默认。"""
    try:
        pt = float((spec or {}).get("label_pt") or 10.0)
    except (TypeError, ValueError):
        pt = 10.0
    if pt <= _DENSE_PT + 0.5:
        return _DENSE_CHAR_W, _DENSE_WIDE_W, _DENSE_FS_CM
    return _CHAR_W, _WIDE_W, _FS_CM


# ---------------------------------------------------------------------------
# 障碍上下文（B19-5 ctx.score 唯一实现搬入；坐标 = 引擎坐标）
# ---------------------------------------------------------------------------
def rail_runs(drawing):
    """轨与地挂线（自 tikz_emit._rail_runs 平移搬入；引擎坐标）。"""
    runs = []
    hook = None
    dia = drawing.get("diamond")
    br = drawing.get("bridge")
    if dia:
        hook = tuple(drawing.get("ground_hook") or (0.0, 4.5, 0.0, 5.0))
        return runs, hook
    if br:
        row_t, row_d = br["row_t"], br["row_d"]
        for row, key, net in ((row_t, "taps_t", br["rp"]),
                              (row_d, "taps_d", br["rm"])):
            xs = sorted(set(br.get(key) or []))
            for idx in range(len(xs) - 1):
                runs.append(([(xs[idx], row), (xs[idx + 1], row)],
                             net, "rail"))
        if drawing.get("ground") and drawing["ground"] == br.get("j0"):
            hook = (0.0, row_d + 0.5, 0.0, row_d + 1.0)
        return runs, hook
    srow = drawing.get("supply_row")
    if drawing.get("supply") and srow is not None:
        xs = sorted({p[0] for p in drawing.get("supply_taps") or []})
        for idx in range(len(xs) - 1):
            runs.append(([(xs[idx], srow), (xs[idx + 1], srow)],
                         drawing["supply"], "rail"))
    grow = drawing.get("gnd_row")
    if drawing.get("gnd_taps") and grow is not None:
        xs = sorted({p[0] for p in drawing["gnd_taps"]})
        for idx in range(len(xs) - 1):
            runs.append(([(xs[idx], grow), (xs[idx + 1], grow)],
                         drawing["ground"], "rail"))
        if drawing.get("ground"):
            hook = (xs[0], grow, xs[0], grow + 0.5)
    return runs, hook


def wire_segments(drawing, merge=False):
    """全部导线段（wires + 轨 + 地挂线 + 运放锚点引线；引擎坐标，去重）。

    merge=True：同一折线里方向不变的相邻小段先合并成一条长墨迹，与
    SVG 渲染侧的段合并口径一致（v1.7.3 T1 Route B）。不合并时，折线
    拐点恰好落在标签核心区内会让"两端都在盒外"的前置条件失效，把
    真实穿越误判成引脚连接（G18 的 C1、G26 的 10kΩ 即此）。

    v1.7.4：补 U/OPAMP 块的锚点引线——tikz_emit 对运放端子发射
    tpos→bc（正交）或 tpos→mid→bc（L 形）引线墨迹，构造侧此前看不见
    （G19 的 R2a 位号被兜底放进 U2 的 out 引线墨迹里，渲染必红）。
    路径与 tikz_emit 的运放引线发射逐字对齐。
    """
    wires = _dedupe_wires(drawing.get("wires", []))
    runs, hook = rail_runs(drawing)
    all_runs = list(wires) + list(runs)
    if hook:
        x_t, y_t, x_s, y_s = hook
        all_runs.append(([(x_t, y_t), (x_s, y_s)], drawing.get("ground"), "gnd"))
    for blk in drawing.get("blocks", []):
        if blk.get("type") not in ("U", "OPAMP"):
            continue
        bc = _rect_center(blk["rect"])
        for tpos in (blk.get("terminals") or {}).values():
            dx = tpos[0] - bc[0]
            dy = tpos[1] - bc[1]
            if abs(dx) < 1e-6 or abs(dy) < 1e-6:
                pts = [(tpos[0], tpos[1]), (bc[0], bc[1])]
            else:
                pts = [(tpos[0], tpos[1]), (bc[0], tpos[1]), (bc[0], bc[1])]
            all_runs.append((pts, str(blk.get("name")), "opamp_lead"))
    segs = []
    for pts, _net, _owner in all_runs:
        pts = list(pts)
        if merge and len(pts) > 2:
            rp = [pts[0]]
            for p in pts[1:]:
                if len(rp) >= 2:
                    ax, ay = rp[-1][0] - rp[-2][0], rp[-1][1] - rp[-2][1]
                    bx, by = p[0] - rp[-1][0], p[1] - rp[-1][1]
                    if abs(ax * by - ay * bx) < 1e-9 and (ax * bx + ay * by) > 0:
                        rp[-1] = p
                        continue
                rp.append(p)
            pts = rp
        for idx in range(len(pts) - 1):
            segs.append((tuple(pts[idx]), tuple(pts[idx + 1])))
    return segs


def junction_dots(drawing, segs=None):
    """分支数 ≥3 的结点圆点（引擎坐标）。"""
    segs = wire_segments(drawing) if segs is None else segs
    # 端点统计须与渲染口径一致：run 端点 + 元件引脚 + 块端子
    end_count = {}
    for pts, _net, _owner in _dedupe_wires(drawing.get("wires", [])):
        if len(pts) < 2:
            continue
        for p in (pts[0], pts[-1]):
            k = (round(p[0], 3), round(p[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    runs, hook = rail_runs(drawing)
    for pts, _net, _owner in runs:
        if len(pts) < 2:
            continue
        for p in (pts[0], pts[-1]):
            k = (round(p[0], 3), round(p[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    if hook:
        k = (round(hook[0], 3), round(hook[1], 3))
        end_count[k] = end_count.get(k, 0) + 1
        k = (round(hook[2], 3), round(hook[3], 3))
        end_count[k] = end_count.get(k, 0) + 1
    for dev in drawing.get("devices", []):
        for pin in dev["pins"]:
            k = (round(pin[0], 3), round(pin[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    for blk in drawing.get("blocks", []):
        for tpos in blk.get("terminals", {}).values():
            k = (round(tpos[0], 3), round(tpos[1], 3))
            end_count[k] = end_count.get(k, 0) + 1
    return [k for k, cnt in sorted(end_count.items()) if cnt >= 3]


def _dedupe_wires(wires):
    seen = set()
    out = []
    for pts, net, owner in wires or []:
        key = (tuple((round(p[0], 3), round(p[1], 3)) for p in pts),
               str(net))
        if key in seen:
            continue
        seen.add(key)
        out.append((pts, net, owner))
    return out


def _box_pt_dist(pt, box):
    x, y = pt
    dx = max(box[0] - x, 0.0, x - box[2])
    dy = max(box[1] - y, 0.0, y - box[3])
    return (dx * dx + dy * dy) ** 0.5


def _box_seg_dist(box, p1, p2):
    best = 1e9
    pts = [(box[0], box[1]), (box[2], box[1]), (box[2], box[3]),
           (box[0], box[3]), ((box[0] + box[2]) / 2.0,
                              (box[1] + box[3]) / 2.0)]
    for px, py in pts:
        ax, ay = p1
        bx, by = p2
        abx, aby = bx - ax, by - ay
        L2 = abx * abx + aby * aby
        if L2 < 1e-12:
            d = ((px - ax) ** 2 + (py - ay) ** 2) ** 0.5
        else:
            t = max(0.0, min(1.0, ((px - ax) * abx + (py - ay) * aby) / L2))
            d = ((px - ax - t * abx) ** 2 + (py - ay - t * aby) ** 2) ** 0.5
        best = min(best, d)
    return best


def _boxes_overlap(b1, b2):
    return (b1[0] < b2[2] and b2[0] < b1[2]
            and b1[1] < b2[3] and b2[1] < b1[3])


def _seg_rect_hit(p1, p2, x0, y0, x1, y1):
    """线段是否穿过矩形内部（Liang-Barsky；保留给精确几何探针复用）。"""
    dx = p2[0] - p1[0]
    dy = p2[1] - p1[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, p1[0] - x0), (dx, x1 - p1[0]),
                 (-dy, p1[1] - y0), (dy, y1 - p1[1])):
        if abs(p) < 1e-12:
            if q < 0:
                return False
            continue
        r = q / p
        if p < 0:
            if r > t1:
                return False
            if r > t0:
                t0 = r
        else:
            if r < t0:
                return False
            if r < t1:
                t1 = r
    return t0 < t1


def _box_box_dist(b1, b2):
    dx = max(b2[0] - b1[2], b1[0] - b2[2], 0.0)
    dy = max(b2[1] - b1[3], b1[1] - b2[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5


class _LabelCtx(object):
    """避让上下文：导线段 / 结点圆 / 已放置标签盒（引擎坐标）。"""

    def __init__(self, segs, dots):
        self.segs = segs
        self.dots = dots
        self.placed = []      # (box, text, owner)

    def score(self, boxes, owner=None):
        """B19-5 口径：1.0×导线距 + 2.0×结点距 + 1.5×已置标签距（越大越好）。

        v1.7.1 A：增加 wire crossing core penalty（每段 -5）。当所有候选面
        都被 r26 挡住时（典型密集布局），兜底逻辑按 cand=(..., -sc, rank)
        选面——这个 penalty 让"穿导线核心区"的面 sc 更低 → -sc 更高 → cand
        更差 → 不被选中，与 label-on-wire 的 high 级口径一致。
        """
        s = 0.0
        hard = False
        others = [(b, t, d) for b, t, d in self.placed if d != owner]

        def pad(b):
            return [b[0] - 0.12, b[1] - 0.12, b[2] + 0.12, b[3] + 0.12]

        def _wire_crosses_core(box):
            """检查导线段是否接触 box shrink=0.15 内部核心区。

            v1.7.4：五点采样改 Liang–Barsky 正长相交（_seg_rect_hit），
            与 lint_state 的 r26 核心区检查同口径——评分惩罚只有跟构造
            判据一致，兜底字典序才不会把"压线面"当次优解放行。
            """
            bw = box[2] - box[0]
            bh = box[3] - box[1]
            if bw <= 0 or bh <= 0:
                return 0
            sw, sh = bw * 0.15, bh * 0.15
            ix0, iy0 = box[0] + sw, box[1] + sh
            ix1 = box[2] - sw
            iy1 = box[3] - sh
            cnt = 0
            for p1, p2 in self.segs:
                if _seg_rect_hit(p1, p2, ix0, iy0, ix1, iy1):
                    cnt += 1
            return cnt

        for box in boxes:
            pb = pad(box)
            d1 = min((_box_seg_dist(pb, p1, p2) for p1, p2 in self.segs),
                     default=9.9)
            d2 = min((_box_pt_dist(dp, pb) for dp in self.dots), default=9.9)
            d3 = min((_box_box_dist(pb, pad(b)) for b, _t, _d in others),
                     default=9.9)
            s += 1.0 * min(d1, 1.5) + 2.0 * min(d2, 1.5) + 1.5 * min(d3, 1.5)
            # v1.7.1 A：wire crossing core penalty（soft，让兜底倾向避开）
            s -= 5.0 * _wire_crosses_core(box)
            if d2 < 0.10 or d1 < 0.06 or any(_boxes_overlap(pb, pad(b))
                                             for b, _t, _d in others):
                hard = True
        return s, hard

    def place(self, box, text, owner):
        self.placed.append((box, text, owner))


# ---------------------------------------------------------------------------
# 候选面（引擎坐标；above = -y，below = +y）
# ---------------------------------------------------------------------------
_FACE_ORDER_BASE = ("right", "left", "above", "below",
                    "above-right", "above-left", "below-right", "below-left")
# 两端件按本体取向给面优先级（教科书惯例：水平本体上/下标注，竖直本体
# 右/左标注）——避免宽值标签伸进走线方向的邻居区
_VERT_ORDER = ("right", "left", "above", "below",
               "above-right", "above-left", "below-right", "below-left")
_HORZ_ORDER = ("above", "below", "right", "left",
               "above-right", "above-left", "below-right", "below-left")
_ORIENT_ORDER = {
    # v1.7.1 A-fix：末位补斜角面——三端块四个正面全脏时（G1 的 Q₁：
    # left/above/below 被端子走廊拦、right 被邻居标签占），兜底此前只能
    # 落回正面硬伤面；斜角面常净（above-left 渲染已验），有净面就不许
    # 落红。斜角优先同侧（left 取向先 left 系斜角）。
    "left": ("left", "above", "below", "right",
             "above-left", "below-left", "above-right", "below-right"),
    "right": ("right", "above", "below", "left",
              "above-right", "below-right", "above-left", "below-left"),
    "vert": ("right", "left", "above", "below",
             "above-right", "above-left", "below-right", "below-left"),
}
# IC 位号优先放块正上方：左右面正中是引脚引出线，位号居中骑上去会被
# 导线横穿（G22 的 IC₁ 正是此病）；而 above-right 又会让位号探出画面右
# 边界、把整图撑宽（G22 因此 1.97:1 超宽）。正上方两者都避开。
_IC_ORDER = ("above", "above-right", "below-right", "below",
             "above-left", "below-left", "right", "left")
_VAL_W = 1.0     # 值标签估宽系数（校准后不再放大——放大反而制造假硬伤）


def _face_boxes(bc, rect, text, wide=False, metrics=None, gap=None):
    """8 候选盒（引擎坐标；内缘 = 本体边 + GAP）。rect=(x0,y0,x1,y1)。"""
    xr, xl, yt, yb = rect[2], rect[0], rect[1], rect[3]
    char_w, wide_w, h = metrics or (_CHAR_W, _WIDE_W, _FS_CM)
    gap = GAP if gap is None else gap
    w = label_width(text, char_w, wide_w) * (_VAL_W if wide else 1.0)
    return {
        "right": [xr + gap, bc[1] - h / 2.0, xr + gap + w, bc[1] + h / 2.0],
        "left": [xl - gap - w, bc[1] - h / 2.0, xl - gap, bc[1] + h / 2.0],
        "above": [bc[0] - w / 2.0, yt - gap - h, bc[0] + w / 2.0, yt - gap],
        "below": [bc[0] - w / 2.0, yb + gap, bc[0] + w / 2.0, yb + gap + h],
        "above-right": [xr + gap, yt - gap - h, xr + gap + w, yt - gap],
        "above-left": [xl - gap - w, yt - gap - h, xl - gap, yt - gap],
        "below-right": [xr + gap, yb + gap, xr + gap + w, yb + gap + h],
        "below-left": [xl - gap - w, yb + gap, xl - gap, yb + gap + h],
    }


def _est_box(cx, cy, text, metrics=None):
    char_w, wide_w, h = metrics or (_CHAR_W, _WIDE_W, _FS_CM)
    w = label_width(text, char_w, wide_w)
    return [cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0]


def _pin_corridor(term, glyph_c, half_band=0.21):
    """三端块端子→字形的引出走廊（v1.7.1 A-fix，退回单③）。

    circuitikz 用 component anchor 画三端符号：端子连线在渲染里被画进
    符号本体——G1 实测（渲染=引擎+(0.53,0.30)，线与标签同系平移）：
    基极线从 B 端子 (2,4) 一路画到条基 (4,4)，集电极/发射极沿块右缘
    (4,2)→(4,4)、(4,6)→(4,4)；引擎 segs 只画到端子为止，这段"引擎看
    不见的延伸墨迹"正是 Q₁ 压基极线的真红线病来源。

    构造侧用引擎坐标从端子 term 向字形中心 glyph_c 铺一条轴向走廊
    （主轴取分量较大者），半宽 half_band 格。des/port 候选盒与之相交
    → 视同压线（并入 r26 桶）。G1 数学验证：Q₁ des left 盒
    [2.79,3.79,3.17,4.21] 与 B 走廊 [2,3.79,4,4.21] 相交被拒、above 面
    净；二端器件渲染墨迹 ⊆ 引擎 body+pin 范围，无需走廊。
    """
    tx, ty = float(term[0]), float(term[1])
    dx, dy = glyph_c[0] - tx, glyph_c[1] - ty
    if abs(dx) <= EPS and abs(dy) <= EPS:
        return None
    if abs(dx) > EPS and abs(dy) > EPS:
        return None     # 斜端子（菱形桥臂）：轴向走廊会铺错方向，跳过
    if abs(dx) >= abs(dy):
        x0, x1 = tx, glyph_c[0]
        y0, y1 = ty - half_band, ty + half_band
    else:
        y0, y1 = ty, glyph_c[1]
        x0, x1 = tx - half_band, tx + half_band
    return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))


# ---------------------------------------------------------------------------
# place_labels：唯一决策入口
# ---------------------------------------------------------------------------
def place_labels(drawing, spec=None, faults=None):
    """输入 embed() 的共享坐标层，输出唯一的标签决定。

    返回 [Label]：{"owner", "kind": "des"|"val"|"port", "text"(TeX),
    "vis", "pos"(文本中心, 引擎坐标), "anchor"(面名), "box"(估计盒),
    "rotate"(度, 仅 faults 注入)}
    """
    spec = spec or {}
    faults = dict(faults or {})
    metrics = _label_metrics(spec)
    _dense = metrics[2] < _FS_CM - 1e-9
    # spec.label_gap 允许逐图登记（与 size_cm / label_pt 同属输入数据，
    # 不是候选面滑轨）——稠密图默认 0.26（G19 的 R3b 被 R2a 本体与两条
    # 竖线夹住需 0.34、G26 的 R1 需 0.20 才能让位）；v1.7.4 起对 10pt 图
    # 同样生效（默认仍 0.28）——G25 的 R1 10kΩ 两侧引线夹 0.825 格缝，
    # 需 0.10 才有核心区净面。
    _default_gap = _DENSE_GAP if _dense else GAP
    try:
        _gap = float(spec.get("label_gap") or _default_gap)
    except (TypeError, ValueError):
        _gap = _default_gap
    gap = _gap
    devices = drawing.get("devices", [])
    blocks = drawing.get("blocks", [])
    ports = drawing.get("ports", [])

    # 稠密图（8pt）按合并后的墨迹判压线，与 SVG 渲染段同口径。
    segs = wire_segments(drawing, merge=metrics[2] < _FS_CM - 1e-9)
    dots = junction_dots(drawing, segs)
    ctx = _LabelCtx(segs, dots)
    # R13/R25/R27 的 lint 同口径集合：body = 两端件本体；三端字形
    # （±0.55）作为软障碍（lint 不查块矩形，但压圆难看）
    own_rect_of = {d["name"]: _rect_xy(d["body_rect"]) for d in devices}
    two_term_centers = [_rect_center(d["body_rect"]) for d in devices]
    glyph_obstacles = [_glyph_rect(b) for b in blocks
                       if b.get("type") in ("Q", "M", "J")]
    # B21-5 修补：矩形块（IC/BLOCK）本体也是标签硬障碍。桌面标签骑在块
    # 边框上会读成乱码（G25 的 10μF 一度压在 IC 下边框）。
    block_rects = [_rect_xy(b["rect"]) for b in blocks
                   if b.get("type") in ("IC", "BLOCK")]
    # v1.7.1 A-fix：三端块端子引出走廊（渲染里画进符号本体的延伸墨迹，
    # 引擎 segs 看不见——见 _pin_corridor）。菱形桥臂端子方向斜、走廊
    # 退化为轴向会误拦，跳过（|dx|/|dy| 同数量级的斜端子不出走廊）。
    corridors = []
    for blk in blocks:
        if blk.get("type") not in ("Q", "M", "J"):
            continue
        g = _glyph_rect(blk)
        glyph_c = ((g[0] + g[2]) / 2.0, (g[1] + g[3]) / 2.0)
        for t in (blk.get("terminals") or {}).values():
            cor = _pin_corridor(t, glyph_c)
            if cor is not None:
                corridors.append(cor)
    # v1.7.1 A-fix：detached 镜像锚点（门 E _anchor_candidates 同源）：
    # 器件 pins + 器件本体中心 + 块端子 + 块矩形中心
    anchors = []
    for d in devices:
        for pin in d["pins"]:
            anchors.append((pin[0], pin[1]))
        r = _rect_xy(d["body_rect"])
        anchors.append(((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0))
    for blk in blocks:
        for t in (blk.get("terminals") or {}).values():
            anchors.append((t[0], t[1]))
        r = _rect_xy(blk["rect"])
        anchors.append(((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0))
    # v1.7.1 A-fix：邻居 body 软旗数据（欧式符号盒边 0.8/1.0 格长，逃过
    # 墨迹口径 <0.6 的符号笔画排除，被当成"走线"咬到邻居标签——G14 的
    # 38.5m 骑 RC 盒左缘即此病）。构造侧把"其他器件/块的 body 矩形"
    # 列为兜底让位障碍；只进 pick 字典序软偏好，不进 acceptable/hard_free
    # （避免密集图失去末位净面而回归）。
    nb_bodies = [(_rect_xy(d["body_rect"]), str(d["name"])) for d in devices]
    nb_bodies += [(_rect_xy(b["rect"]), str(b["name"])) for b in blocks]
    frame = _frame(drawing, devices, blocks, segs)

    labels = []
    repick_info = []      # 与 labels 平行：重选冲突标签所需的 pick 参数

    def lint_state(box, owner):
        """与 tools/sch_lint.py 同判据的构造侧镜像（引擎单位，cell=1）。

        返回 (r26, r_band, r25, r12, r13, r27)。逐条对应：
          R26   核心区穿越（shrink=0.15 Liang-Barsky 正长相交）+ on-dot +
                端子走廊 + detached——几何门真能判到的硬伤桶
          R_band 段内部点（t∈{.25,.5,.75}）落入盒外扩 0.12 且段端点 p1 在
                盒外扩 0.06 之外（sch_lint 镜像；v1.7.4 起为**软旗**——
                它无活门对应（sch_lint 不在 run_all），硬化会把"两侧引线
                夹 0.8 格缝"的稠密位（G25 的 R1 10kΩ）逼进真穿越兜底，
                贴带但穿核干净的面反而是肉眼更优解）
          R25   标注中心距所属两端件本体中心 >1.4
          R12   与已置标签盒相交（pad 0）
          R13   与**他人**两端件本体相交（pad 0；擦到自己的本体不算）
          R27   最近/次近两端件本体中心距差 <0.6
        """
        r26 = False
        r_band = False
        # v1.7.3 T1（Route B）：8pt 稠密图只按"真穿越"判 R26（与
        # tikz_geom_cases 的 label-on-wire 同口径）。10pt 仍保留 sch_lint
        # 的 0.12 外扩采样镜像——它对 8pt 会把"贴着轨 0.02 格但未穿"的
        # 合法净面误判成压线（G15 的 below-left 即此），逼出骑邻居本体的
        # 假净面。
        # v1.7.4：该镜像降为软旗 r_band（0.12 带是"字贴线"级视觉偏好，
        # 不是门的穿越判据）——pick 的 phase-0 仍优先完全净面，兜底字典序
        # 里排在真穿越之后；G25 的 R1 10kΩ 由此才能落到两侧引线之间的
        # 唯一净位（0.10 格 gap 下渲染字缘距引线 ~1px）。
        if metrics[2] >= _FS_CM - 1e-9:
            for p1, p2 in segs:
                for t in (0.25, 0.50, 0.75):
                    mx = p1[0] + (p2[0] - p1[0]) * t
                    my = p1[1] + (p2[1] - p1[1]) * t
                    if box[0] - 0.12 < mx < box[2] + 0.12 \
                            and box[1] - 0.12 < my < box[3] + 0.12:
                        ep_out = not (box[0] - 0.06 < p1[0] < box[2] + 0.06
                                      and box[1] - 0.06 < p1[1] < box[3] + 0.06)
                        if ep_out:
                            r_band = True
                            break
                else:
                    continue
                break
        # v1.7.1 A：完整线段穿 box shrink=0.15 核心区检查——口径与
        # tikz_geom_cases 的 label-on-wire 同源。v1.7.1 A 曾用"两端都在
        # 核心区外 + 五个采样点（t=0.15..0.85）穿入"的近似——跨页长轨
        # 从标签中间穿过时 5 个采样点全部落在框外（G20 '1 V'/'10 kΩ'
        # 等 8 条真实压线漏检的根源，见 test/out/b174-redlist.json）。
        # v1.7.4：改 Liang–Barsky 正长相交（_seg_rect_hit），与门侧
        # _seg_crosses_rect 的求交修复同口径；并取"核心区任意正长接触"
        # ——比门的"两端在外"更严：引线端点落进核心区（G20 10kΩ×2
        # 形态）构造侧也要避开，渲染才可能过肉眼验收。
        if not r26:
            _bw = box[2] - box[0]
            _bh = box[3] - box[1]
            if _bw > 0 and _bh > 0:
                _sw = _bw * 0.15
                _sh = _bh * 0.15
                # v1.7.4：核心区外扩 0.06 格（≈1.7px 规划余量）——渲染侧
                # INTERIOR_EPS=0.6px 之外再吸收估计盒 vs 渲染盒的残差
                # （逐字符模型 mean err ≤0.03 格，个别标签 ≤0.06；G4/G19/
                # F3 的刀锋失效实测：0.24pt-0.6pt 的边缘差在渲染侧翻红）。
                # 这是规划余量（构造侧更严），门判据 INTERIOR_EPS 原值不动。
                _pad = 0.06
                _ix0 = box[0] + _sw - _pad
                _iy0 = box[1] + _sh - _pad
                _ix1 = box[2] - _sw + _pad
                _iy1 = box[3] - _sh + _pad
                for p1, p2 in segs:
                    if _seg_rect_hit(p1, p2, _ix0, _iy0, _ix1, _iy1):
                        r26 = True
                        break
        # R12 镜像 + 0.45 格间隙余量：tikz 门 E 的标签盒是字形组 bbox 带
        # 字号填充（extract_text_labels 的 0.35fs/0.85fs 边距），按 G17 的
        # cell_cm 折算需 ≥0.23 格、G1 需 ≥0.16——取 0.45 覆盖两者
        # （lint 本身 pad=0——这里更严，合法）
        r12 = any(_boxes_overlap(box, [b[0] - 0.225, b[1] - 0.225,
                                       b[2] + 0.225, b[3] + 0.225])
                  for b, _t, _d in ctx.placed)
        # tikz 门 E 的 label-on-dot（mpl lint 没有——两套门都要构造满足）；
        # 门阈值按 cell_cm 折算 G1≈0.15 格，取 0.25 覆盖碎片盒膨胀
        if any(_box_pt_dist(dp, box) < 0.25 for dp in dots):
            r26 = True     # on-dot 与压线同级（门 E blocker），并入 r26 桶
        # v1.7.1 A-fix：三端块端子引出走廊（渲染里画进符号本体的延伸
        # 墨迹）——候选盒与之相交视同压线，同级并入 r26 桶
        if any(_boxes_overlap(box, cor) for cor in corridors):
            r26 = True
        # v1.7.1 A-fix：detached 镜像（门 E check_label_detached：标签中心
        # 距最近本体锚点 > 1.5 格）——斜角面可能把标签放到飘远区
        # （G3/G15/G16/G20 回归），构造侧同口径拦下并入 r26 桶
        if anchors:
            _cx = (box[0] + box[2]) / 2.0
            _cy = (box[1] + box[3]) / 2.0
            if min(math.hypot(_cx - a[0], _cy - a[1]) for a in anchors) > 1.5:
                r26 = True
        r13 = False
        for d in devices:
            r = _rect_xy(d["body_rect"])
            if r == own_rect_of.get(owner):
                continue
            if _boxes_overlap(box, r):
                r13 = True
                break
        c = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        r25 = False
        own_c = _owner_center(owner, devices)
        if own_c is not None and \
                math.hypot(c[0] - own_c[0], c[1] - own_c[1]) > R25_MAX:
            r25 = True
        r27 = False
        if len(two_term_centers) >= 2:
            # Z1.5 边界修复：R27 是"最近/次近两端件中心距差"，少于 2 个
            # 其他两端件时条件不存在（脏测试 #2 单元件图在此 IndexError）
            ds = sorted(math.hypot(c[0] - bx, c[1] - by)
                        for bx, by in two_term_centers)
            if ds[1] - ds[0] < R27_MARGIN - 1e-9:
                r27 = True
        return r26, r_band, r25, r12, r13, r27

    def hard_free(box, owner, own_block=None):
        """硬伤判定（不含 R27 边际软伤）：压线/出画布/压器件/压块框。

        R27 只约束"两个两端件的间距太密"，属密集布局里不可免的软伤
        （见 pick 兜底字典序把它排在最后），不该阻断"位号让面给数值"。
        注意不能叫 hard：本函数内菱形分支有局部变量 hard=bool。
        """
        r26, r_band, r25, r12, r13, _r27 = lint_state(box, owner)
        frame_v = frame is not None and (box[0] < frame[0]
                                         or box[1] < frame[1]
                                         or box[2] > frame[2]
                                         or box[3] > frame[3])
        glyph = any(_boxes_overlap(box, g) for g in glyph_obstacles
                    if own_block is None or g != own_block)
        on_block = any(_boxes_overlap(box, [r[0] - 0.06, r[1] - 0.06,
                                            r[2] + 0.06, r[3] + 0.06])
                       for r in block_rects)
        # v1.7.4：r_band（0.12 贴带）在让位交换里仍按硬伤拦——交换是
        # "位号挪去更差面换数值净面"，挪过去的新面必须完全净。
        return not (r26 or r_band or r25 or r12 or r13 or frame_v or glyph
                    or on_block)

    def gate_free(box, owner, own_block=None):
        """repick 用：只拦几何门真能判到的硬伤（压线/压标签/出画布/压字形/
        压块框）。R25（距本体中心）与 R13（压他人本体盒）是引擎侧估计，
        几何门不判；repick 若按它们拦，会把"视觉上没问题但估计盒偏大"的
        净面判死，逼回压线面（G25 的 VCC/C1 即此）。"""
        r26, r_band, _r25, r12, _r13, _r27 = lint_state(box, owner)
        frame_v = frame is not None and (box[0] < frame[0]
                                         or box[1] < frame[1]
                                         or box[2] > frame[2]
                                         or box[3] > frame[3])
        glyph = any(_boxes_overlap(box, g) for g in glyph_obstacles
                    if own_block is None or g != own_block)
        on_block = any(_boxes_overlap(box, [r[0] - 0.06, r[1] - 0.06,
                                            r[2] + 0.06, r[3] + 0.06])
                       for r in block_rects)
        # v1.7.4：repick 保守起见仍拦 r_band（贴带）——repick 只在标签互压
        # 时触发，放宽会让重选面落进"贴带且压他人本体"的组合
        # （G3/G14/G15/G17 回归实测）。
        return not (r26 or r_band or r12 or frame_v or glyph or on_block)

    def acceptable(box, owner, own_block=None):
        """lint 全净 + 不出画布 + 不压三端字形（pick 的净面判据）。

        v1.7.4：r_band（0.12 贴带）不再阻断 acceptable——贴带但核心区
        干净的面是"字贴线"级（肉眼可读），比兜底逼出来的真穿越面优；
        phase-0 仍会优先完全净面（见 pick）。
        """
        r26, _r_band, r25, r12, r13, r27 = lint_state(box, owner)
        frame_v = frame is not None and (box[0] < frame[0]
                                         or box[1] < frame[1]
                                         or box[2] > frame[2]
                                         or box[3] > frame[3])
        glyph = any(_boxes_overlap(box, g) for g in glyph_obstacles
                    if own_block is None or g != own_block)
        on_block = any(_boxes_overlap(box, [r[0] - 0.06, r[1] - 0.06,
                                            r[2] + 0.06, r[3] + 0.06])
                       for r in block_rects)
        # v1.7.3 T1（Route B）：8pt 稠密图里 R27（两端件密度）是纯质量
        # 软旗、不是几何门 finding；若让它阻断"可接受"，密集图会被迫走
        # 兜底去选压线的面（G18 的 RL right 即此）。稠密图只按硬伤判。
        _r27 = r27 if metrics[2] >= _FS_CM - 1e-9 else False
        return not (r26 or r25 or r12 or r13 or _r27 or frame_v or glyph
                    or on_block)

    def pick(owner, bc, rect, text, order, exclude_faces=(), wide=False,
             own_block=None):
        """按面优先级选首个"lint 全净"候选；全不净才按 lint 严重度择少。

        兜底字典序 = (R26, R12, R13, 出画布, 压三端字形, R_nb, R27,
        R25, -分, 优先级)——blocker 让位优先，必红/硬伤旗（R26/R12/R13/
        出画布/压三端字形）居中，质量软旗（R27/R25，非门 E finding）最后。
        """
        cands = _face_boxes(bc, rect, text, wide=wide, metrics=metrics,
                            gap=gap)
        forced = faults.get(owner)
        if isinstance(forced, str) and forced.startswith("face:") \
                and forced[5:] in cands:
            return cands[forced[5:]], forced[5:]     # 测试注入：强制候选面
        best = None
        # v1.7.1 A-fix：两阶段净面。第一阶段要求"lint 全净且不压邻居
        # body"（欧式符号盒边 0.8/1.0 格长是字形墨迹，逃过墨迹口径
        # <0.6 排除，会咬到贴着邻居本体的标签——G14 的 38.5m 骑 RC 盒
        # 左缘）；全不净才退第二阶段旧行为（避免密集图失去末位候选）。
        for phase in (0, 1):
            for rank, face in enumerate(order):
                if face in exclude_faces:
                    continue
                box = cands[face]
                ok = acceptable(box, owner, own_block)
                if ok and phase == 0:
                    # v1.7.4：phase-0 追加 r_band（0.12 贴带）与邻居 body
                    # 双软旗——完全净面存在时优先；全无净面才退 phase-1
                    # 接受"贴带但核心区干净"的面（G25 的 R1 10kΩ）。
                    if any(_boxes_overlap(box, r)
                           for r, own in nb_bodies if own != owner):
                        ok = False
                    if ok:
                        _ok26, _rb, _r25x, _r12x, _r13x, _r27x = \
                            lint_state(box, owner)
                        if _rb:
                            ok = False
                if ok:
                    return box, face
                r26, r_band, r25, r12, r13, r27 = lint_state(box, owner)
                frame_v = frame is not None and (box[0] < frame[0]
                                                 or box[1] < frame[1]
                                                 or box[2] > frame[2]
                                                 or box[3] > frame[3])
                glyph = any(_boxes_overlap(box, g)
                            for g in glyph_obstacles
                            if own_block is None or g != own_block)
                on_block = any(_boxes_overlap(
                    box, [r[0] - 0.06, r[1] - 0.06,
                          r[2] + 0.06, r[3] + 0.06]) for r in block_rects)
                sc, _hard = ctx.score([box], owner=None)
                # v1.7.1 A-fix：邻居 body 软旗（欧式符号盒边咬邻居标签）——
                # 兜底字典序里排在压三端字形之后、R27 之前：不重叠邻居本体
                # 的面优先于重叠面，两者门禁同态（软旗不是门 E finding）。
                r_nb = any(_boxes_overlap(box, r) for r, own in nb_bodies
                           if own != owner)
                # on_block 排最前：压块边框是几何门的 blocker
                # （label-on-border），宁可让标签退到有导线穿过的净区
                # （既有形态），也不能骑框线。
                # v1.7.1 A-fix：r25（离 owner 远）与 r27（两端件密度）是纯
                # 质量软旗、不是门 E finding；而 r13/r_nb（压邻居 body）在
                # 墨迹口径下是欧式盒边 0.8/1.0 格长字形墨迹——渲染必红的
                # label-on-wire。兜底让位顺序必须与此同态：必红旗在前，
                # 质量软旗最后（G14 38.5m 曾因 r25 压过 r13 而选了骑 RC
                # 盒左缘的 right，渲染红）。
                cand = (int(on_block), int(r26), int(r12),
                        int(r13), int(r_band), int(frame_v), int(glyph),
                        int(r_nb), int(r27), int(r25), -sc, rank)
                if _DEBUG_PICK:
                    print("      cand %-5s %-12s %s box=%s" %
                          (owner, face, cand[:-2], [round(v, 2) for v in box]))
                if best is None or cand < best[0]:
                    best = (cand, box, face)
        if _DEBUG_PICK:
            print("    [pick %s/%s] FALLBACK -> %s" % (owner, text, best[2]))
        _cand, box, face = best
        return box, face

    def emit(owner, kind, text, box, face, rotate=0.0, repick=None):
        entry = {"owner": owner, "kind": kind, "text": text,
                 "vis": vis_text(text),
                 "pos": ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0),
                 "anchor": face, "box": list(box)}
        if rotate:
            entry["rotate"] = rotate
        labels.append(entry)
        repick_info.append(repick)
        ctx.place(box, text, owner)

    # ---- 1. 两端件（位号先定，数值避开位号）----
    for dev in devices:
        name = dev["name"]
        rect = _rect_xy(dev["body_rect"])
        bc = _rect_center(dev["body_rect"])
        pins = dev["pins"]
        diagonal = (len(pins) >= 2 and abs(pins[0][0] - pins[1][0]) > EPS
                    and abs(pins[0][1] - pins[1][1]) > EPS)
        des = des_tex(name)
        val = val_tex(dev.get("value"), dev.get("type"))
        suppress = faults.get(name) == "nodes"
        rotate = 45.0 if faults.get(name) == "rot45" else 0.0
        if diagonal:
            # 斜置（菱形臂）：法向外侧定偏移（B19-4 常量 0.55/1.05），
            # 外法线取"远离菱形中心"侧；构造硬伤时回退评分选面
            t1, t2 = (pins[0][0], pins[0][1]), (pins[1][0], pins[1][1])
            mid = ((t1[0] + t2[0]) / 2.0, (t1[1] + t2[1]) / 2.0)
            dvec = (t2[0] - t1[0], t2[1] - t1[1])
            dl = (dvec[0] ** 2 + dvec[1] ** 2) ** 0.5 or 1.0
            nx, ny = -dvec[1] / dl, dvec[0] / dl
            dc = _diamond_center(devices)
            if dc is not None:
                to_c = (mid[0] - dc[0], mid[1] - dc[1])
                if nx * to_c[0] + ny * to_c[1] < 0:
                    nx, ny = -nx, -ny
            if not suppress:
                dbox = _est_box(mid[0] + nx * 0.55, mid[1] + ny * 0.55, des,
                                metrics=metrics)
                _sc, hard = ctx.score([dbox], owner=name)
                if hard or not acceptable(dbox, name):
                    dbox, face = pick(name, bc, rect, des, _FACE_ORDER_BASE)
                else:
                    face = "diag"
                emit(name, "des", des, dbox, face, rotate=rotate,
                     repick={"owner": name, "bc": bc, "rect": rect,
                             "text": des, "order": _FACE_ORDER_BASE})
                if val:
                    vbox = _est_box(mid[0] + nx * 1.05, mid[1] + ny * 1.05,
                                    val, metrics=metrics)
                    _sc, hard = ctx.score([vbox], owner=None)
                    if hard or not acceptable(vbox, name):
                        vbox, face = pick(name, bc, rect, val,
                                          _FACE_ORDER_BASE, wide=True)
                    else:
                        face = "diag"
                    emit(name, "val", val, vbox, face,
                         repick={"owner": name, "bc": bc, "rect": rect,
                                 "text": val, "order": _FACE_ORDER_BASE,
                                 "wide": True})
            continue
        if not suppress:
            order = _VERT_ORDER if not diagonal and \
                abs(pins[0][0] - pins[1][0]) <= EPS else _HORZ_ORDER
            box, face = pick(name, bc, rect, des, order)
            val_given = None
            if val:
                # 数值比位号宽，净面更紧。若"避开位号面"后数值已无净面
                # 可选（G3 的 2kΩ 只剩 left，而 R_E 恰好占了 left），位号
                # 让位：位号重选到另一个净面，把原面让给数值。
                vboxes = _face_boxes(bc, rect, val, wide=True,
                                     metrics=metrics, gap=gap)
                if not any(acceptable(vboxes[f], name)
                           for f in order if f != face):
                    b2, f2 = pick(name, bc, rect, des, order,
                                  exclude_faces=(face,))
                    if f2 != face and hard_free(b2, name):
                        box, face = b2, f2
                    elif acceptable(vboxes[face], name):
                        # 位号让不出硬净面：交换——位号挪到一个"只有位号
                        # 放得下"的面（如压源符号旁，数值太宽必压），把
                        # 位号原面直接让给数值（G26 的 R1：right 给 10kΩ，
                        # R1 去 left）。
                        dboxes = _face_boxes(bc, rect, des,
                                             metrics=metrics, gap=gap)
                        for f in order:
                            if f == face:
                                continue
                            if hard_free(dboxes[f], name):
                                val_given = (vboxes[face], face)
                                box, face = dboxes[f], f
                                break
            emit(name, "des", des, box, face, rotate=rotate,
                 repick={"owner": name, "bc": bc, "rect": rect,
                         "text": des, "order": order})
        else:
            val_given = None
        if val and not suppress:
            if val_given is not None:
                vbox, vface = val_given
            else:
                vbox, vface = pick(name, bc, rect, val, order,
                                   exclude_faces=(face,), wide=True)
            emit(name, "val", val, vbox, vface,
                 repick={"owner": name, "bc": bc, "rect": rect,
                         "text": val, "order": order, "wide": True})

    # ---- 2. 块（Q/M/J/U/门/IC/Block/Sum——同一个 4 面评分）----
    for blk in blocks:
        name = str(blk["name"])
        rect = _rect_xy(blk["rect"])
        btype = blk.get("type")
        bc = _rect_center(blk["rect"])
        face_rect = rect
        if btype in ("Q", "M"):
            pair = [blk.get("terminals", {}).get(k)
                    for k in (("C", "E") if btype == "Q" else ("D", "S"))]
            pair = [p for p in pair if p]
            if pair:
                bc = (sum(p[0] for p in pair) / len(pair),
                      sum(p[1] for p in pair) / len(pair))
            # 位号选面以字形矩形为基准（mpl 的三端字形 ±0.55 格，比块
            # 包络外凸——包络是 B..C/E 跨距，含大量空白引线区）
            face_rect = _glyph_rect(blk)
        ctrl = None
        for key in ("B", "G", "in1"):
            if key in blk.get("terminals", {}):
                ctrl = blk["terminals"][key]
                break
        if btype == "IC":
            order = _IC_ORDER
        elif ctrl is not None and abs(ctrl[0] - bc[0]) > EPS:
            order = _ORIENT_ORDER["left" if ctrl[0] < bc[0] else "right"]
        else:
            order = _ORIENT_ORDER["vert"]
        if faults.get(name) == "nodes":
            continue
        own_glyph = _glyph_rect(blk) if btype in ("Q", "M", "J") else None
        box, face = pick(name, bc, face_rect, des_tex(name), order,
                         own_block=own_glyph)
        rotate = 45.0 if faults.get(name) == "rot45" else 0.0
        emit(name, "des", des_tex(name), box, face, rotate=rotate,
             repick={"owner": name, "bc": bc, "rect": face_rect,
                     "text": des_tex(name), "order": order,
                     "own_block": own_glyph})

    # ---- 3. 端口名（spec 给了才印；自动名永远不印）----
    for port in ports:
        pname = str(port.get("name", "") or "")
        if not pname or not pname[0].isalpha():
            continue
        text = port_tex(pname)
        if text is None:
            continue
        x, row = port["pos"]
        box, face = pick(pname, (x, row), (x, row, x, row), text,
                         _FACE_ORDER_BASE)
        emit(pname, "port", text, box, face,
             repick={"owner": pname, "bc": (x, row),
                     "rect": (x, row, x, row), "text": text,
                     "order": _FACE_ORDER_BASE})

    # ---- 4. B21-4 标签盒相交的有界消解 ----
    # 贪心顺序放置下，后放的标签若所有候选面都不净，兜底按
    # (R26,R25,R12,...) 择少，可能选中与他人标签盒相交的面（G17 实测
    # '47kΩ'×'3.3kΩ'：B21-4 导线端点吸附引脚（wp）后，先前借用的导线
    # 缺口变压线面，兜底择少落到相交面）。只对确实相交的标签做有界重选：
    # 摘除自己的旧盒 → 排除当前面重选 → 新盒与任何其他标签盒都不相交
    # 才接受；否则回滚、换试对侧；双侧都无净面则保持现状（lint 如实报
    # 红）。没有盒相交的布局逐字节不变。
    def _try_repick(idx):
        info = repick_info[idx]
        if not info:
            return False
        lb = labels[idx]
        old_box = tuple(lb["box"])
        # ctx.placed 里存的 box 是 pick/_est_box 返回的原始 list（或 tuple），
        # 按值逐元素匹配后 pop，不能依赖类型相等的 list.remove
        target = None
        for k, (b, t, d) in enumerate(ctx.placed):
            if (d == lb["owner"] and t == lb["text"] and len(b) == 4
                    and all(abs(float(b[m]) - old_box[m]) < 1e-9
                            for m in range(4))):
                target = k
                break
        if target is None:
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG repick %s: remove miss %r\n"
                                 % (lb["owner"], (old_box, lb["text"],
                                                  lb["owner"])))
            return False
        ctx.placed.pop(target)
        box, face = pick(info["owner"], info["bc"], info["rect"],
                         info["text"], info["order"],
                         exclude_faces=(lb["anchor"],),
                         wide=info.get("wide", False),
                         own_block=info.get("own_block"))
        new_box = tuple(box)
        if any(_boxes_overlap(new_box, tuple(o["box"]))
               for k, o in enumerate(labels) if k != idx):
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG repick %s: picked %s clash, rollback\n"
                                 % (lb["owner"], face))
            ctx.place(old_box, lb["text"], lb["owner"])     # 回滚
            return False
        # v1.7.3 T1（Route B）：重选面必须硬净（压线/压本体/出画布/压块框
        # 全 0）。旧实现只查标签-标签相交，会把"不撞标签但骑导线"的面当
        # 成功（G18 的 RL 由 above 重选到 right，正穿 net=0 竖线）。
        if not gate_free(box, info["owner"], info.get("own_block")):
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG repick %s: picked %s not gate-free, rollback\n"
                                 % (lb["owner"], face))
            ctx.place(old_box, lb["text"], lb["owner"])     # 回滚
            return False
        if os.environ.get("SCH_LABELS_DEBUG"):
            sys.stderr.write("DBG repick %s: %s -> %s OK\n"
                             % (lb["owner"], lb["anchor"], face))
        lb["box"] = list(box)
        lb["anchor"] = face
        lb["pos"] = ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0)
        ctx.place(box, lb["text"], lb["owner"])
        return True

    for _round in range(3):
        pair = None
        for i in range(len(labels)):
            for j in range(i + 1, len(labels)):
                if _boxes_overlap(tuple(labels[i]["box"]),
                                  tuple(labels[j]["box"])):
                    pair = (i, j)
                    break
            if pair:
                break
        if pair is None:
            break
        if os.environ.get("SCH_LABELS_DEBUG"):
            sys.stderr.write("DBG round %d pair=%s/%s\n"
                             % (_round, labels[pair[0]]["owner"],
                                labels[pair[1]]["owner"]))
        if not (_try_repick(pair[1]) or _try_repick(pair[0])):
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG round %d: both repick failed\n" % _round)
            break

    if _DEBUG_PICK:
        for _lb in labels:
            print("    FINAL %-6s %-10s face=%-12s flags=%s"
                  % (_lb["owner"], _lb["vis"], _lb["anchor"],
                     lint_state(_lb["box"], _lb["owner"])[:4]))
    return labels


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _rect_xy(r):
    """(x0,y0,x1,y1) 归一（引擎坐标；embed 的 rect 可能给的是对角点序）。"""
    return (min(r[0], r[2]), min(r[1], r[3]),
            max(r[0], r[2]), max(r[1], r[3]))


def _rect_center(r):
    r = _rect_xy(r)
    return ((r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0)


def _glyph_rect(blk):
    """三端块的字形矩形（引擎坐标）：符号中心（C/E 或 D/S 中点）±0.55。

    与 mpl 旧布置代码的 glyph_rows 提示一致；块包络（B..C/E 跨距）
    含大量引线空白，不能当字形外沿用。
    """
    bc = _rect_center(blk["rect"])
    tset = blk.get("terminals", {})
    pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
    if pair:
        bc = (sum(p[0] for p in pair) / len(pair),
              sum(p[1] for p in pair) / len(pair))
    return (bc[0] - 0.55, bc[1] - 0.55, bc[0] + 0.55, bc[1] + 0.55)


def _owner_center(owner, devices):
    for d in devices:
        if d["name"] == owner:
            return _rect_center(d["body_rect"])
    return None


def _diamond_center(devices):
    """斜置臂中点平均（B19-4 口径；引擎坐标）。"""
    mids = []
    for dev in devices:
        pp = dev.get("pins") or []
        if len(pp) >= 2:
            dx = pp[1][0] - pp[0][0]
            dy = pp[1][1] - pp[0][1]
            if abs(dx) > EPS and abs(dy) > EPS:
                mids.append(((pp[0][0] + pp[1][0]) / 2.0,
                             (pp[0][1] + pp[1][1]) / 2.0))
    if not mids:
        return None
    return (sum(m[0] for m in mids) / len(mids),
            sum(m[1] for m in mids) / len(mids))


def _frame(drawing, devices, blocks, segs):
    """几何包络 + FRAME_PAD（标注不出内容区；两后端同一约束）。"""
    xs, ys = [], []
    for p1, p2 in segs:
        xs.extend((p1[0], p2[0]))
        ys.extend((p1[1], p2[1]))
    for d in devices:
        r = _rect_xy(d["body_rect"])
        xs.extend((r[0], r[2]))
        ys.extend((r[1], r[3]))
    for b in blocks:
        r = _rect_xy(b["rect"])
        xs.extend((r[0], r[2]))
        ys.extend((r[1], r[3]))
    for port in drawing.get("ports", []):
        xs.append(port["pos"][0])
        ys.append(port["pos"][1])
    for op in drawing.get("opens", []):
        xs.append(op["pos"][0])
        ys.append(op["pos"][1])
    if not xs:
        return None
    return (min(xs) - FRAME_PAD, min(ys) - FRAME_PAD,
            max(xs) + FRAME_PAD, max(ys) + FRAME_PAD)


def engine_to_tikz_frame(drawing):
    """引擎→tikz 刚性平移 (x0, y0)：x_t = x - x0；y_t = -(y - y0)。

    唯一出口——emit_tikz 与 parity 的 tex 解析共用，杜绝两套换算。
    """
    xs, ys = [], []
    for pts, _net, _owner in wire_segments_segments(drawing):
        for p in pts:
            xs.append(p[0])
            ys.append(p[1])
    for dev in drawing.get("devices", []):
        for pin in dev["pins"]:
            xs.append(pin[0])
            ys.append(pin[1])
        r = _rect_xy(dev["body_rect"])
        xs.extend((r[0], r[2]))
        ys.extend((r[1], r[3]))
    for blk in drawing.get("blocks", []):
        r = _rect_xy(blk["rect"])
        xs.extend((r[0], r[2]))
        ys.extend((r[1], r[3]))
        for tpos in blk.get("terminals", {}).values():
            xs.append(tpos[0])
            ys.append(tpos[1])
    for pos in drawing.get("nodes", {}).values():
        xs.append(pos[0])
        ys.append(pos[1])
    for op in drawing.get("opens", []):
        xs.append(op["pos"][0])
        ys.append(op["pos"][1])
    for port in drawing.get("ports", []):
        xs.append(port["pos"][0])
        ys.append(port["pos"][1])
    _runs, hook = rail_runs(drawing)
    if hook:
        xs.extend((hook[0], hook[2]))
        ys.extend((hook[1], hook[3]))
    if not xs:
        return (0.0, 0.0)
    return (min(xs), min(ys))


def wire_segments_segments(drawing):
    """(pts, net, owner) runs 列表（wire_segments 的原始形态）。"""
    wires = _dedupe_wires(drawing.get("wires", []))
    runs, hook = rail_runs(drawing)
    all_runs = list(wires) + list(runs)
    if hook:
        x_t, y_t, x_s, y_s = hook
        all_runs.append(([(x_t, y_t), (x_s, y_s)], drawing.get("ground"),
                         "gnd"))
    return all_runs
