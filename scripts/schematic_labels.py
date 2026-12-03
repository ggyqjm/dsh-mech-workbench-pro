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
# v1.14.0 S6 变异钩子（测试注入；生产恒为 None）：
_MUT_L7_OWNER = None      # 位号名：把它塞进自己的符号本体
_MUT_L8_PAIR = None       # (ownerA, ownerB)：把 B 挪到 A 的中心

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
# v1.8.8 试过 0.15→0.19 校准稠密字宽以清 R12/R26：实测把 G20 的
# '10 kΩ' 推进竖轨（tikz 几何门 G20 label-on-wire 红），违反"不许改
# tikz 侧判据/几何"——已回退。mpl 排版根治归 v1.9 合并标注层。
_DENSE_CHAR_W = 0.15
# v1.13.0 S1：des/val 对内间距的**物理契约系数**——gap = 0.28 × 字号(pt)，
# 渲染时按 cell_pt 换算成格（TikZ 通道 1 格 = 1cm）。模块级常量是为了让
# 几何门的变异 MUT-L11 能把它置 0（P3 的 des|val 相压必须转红）。
PAIR_GAP_PT = 0.28
# v1.10.0 T5-D9：mpl 通道专用稠密字宽。实测稠密 8pt 渲染墨迹比名义盒
# 宽 19%~44%（G19 'R1a' 7.48pt → 墨迹 10.8pt；'10 kΩ' 13.32 → 15.84），
# 名义盒偏窄让候选面打分"看不见"真实压线。只在 spec.backend=="mpl" 时
# 覆盖（place_labels(dense_char_w=...)），tikz 主通道仍用 0.15——
# 42 张几何门因此保持不变（G20 不再红）。见 REPORT-v1.10.0 T5-D9。
_MPL_DENSE_CHAR_W = 0.19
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
    """位号 → TeX（R1→R_{1}，RC→R_{C}，VCC/Q1 同规则；B19-5 口径原样搬入）。

    v1.8.4 B：V + 小写语义名（Vin1/Vin2/Vout…）→ 整个后缀进
    \\mathrm 下标（$V_{\\mathrm{in1}}$），避免「V in1」连排像两个词。
    全大写缩写（VCC/VDD/VAC）保持原样——G12 的 VAC 位号已签字冻结，
    且 VCC 是唯一可读的电源缩写，拆下标反而更难认。
    """
    s = str(name)
    mv = re.match(r"^([Vv])([a-z]+\d*)$", s)
    if mv:
        return "$%s_{\\mathrm{%s}}$" % (mv.group(1).upper(), mv.group(2))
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
    raw TeX（$ 开头）原样透传；其余（D0/CLK/Xi/Y）→ 正体。

    v1.8.4 B：V + 小写语义名（可带数字，如 Vin1）一律
    $V_{\mathrm{in1}}$；单字母（a/b）保持正体；全大写缩写（CLK/D0）不动。
    """
    s = str(name)
    if s.startswith("$"):
        return s
    mv = re.fullmatch(r"([Vv])([a-z]+\d*)", s)
    if mv:
        return "$%s_{\\mathrm{%s}}$" % (mv.group(1).upper(), mv.group(2))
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


def _label_metrics(spec, dense_char_w=None):
    """按 spec.label_pt 取 (平均字宽, 宽字符宽, 文本全高)；10pt 为默认。

    dense_char_w：v1.10.0 T5-D9——仅 mpl 通道传入的稠密字宽覆盖
    （0.19；见 _MPL_DENSE_CHAR_W）。tikz 主通道不传，继续用 0.15。
    """
    try:
        pt = float((spec or {}).get("label_pt") or 10.0)
    except (TypeError, ValueError):
        pt = 10.0
    if pt <= _DENSE_PT + 0.5:
        cw = _DENSE_CHAR_W if dense_char_w is None else dense_char_w
        return cw, _DENSE_WIDE_W, _DENSE_FS_CM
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
    # v1.14.0 S4：电源端口化——网格族（drawing 带 power_ports）不再补
    # "横贯页面的轨干道"；每个抽头各挂一个同名电源符号。
    if drawing.get("power_ports"):
        return runs, hook
    # 模板/手工 drawing（inverting_amp 等）仍用**轨**表示：没有 power_ports，
    # 若也删干道，三个地符号会各自独立 → oracle 判地网分裂。保留旧口径。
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


def merge_runs(runs):
    """S5.3f（lead I22）：同网同行/列覆盖求并集，并在所有原点处切段。

    导线 + 电源/地轨一起合并：轨若已被导线覆盖，不再重复发射一次
    （G22 net0 多出 5.0 格就是 rail 与导线各发一次）。
    """
    groups = {}
    eps = 1e-6
    for pts, net, owner in runs or []:
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < eps and abs(a[1] - b[1]) > eps:
                key = (str(net), "v", round(a[0], 6))
                lo, hi = sorted((a[1], b[1]))
            elif abs(a[1] - b[1]) < eps and abs(a[0] - b[0]) > eps:
                key = (str(net), "h", round(a[1], 6))
                lo, hi = sorted((a[0], b[0]))
            else:
                continue
            g = groups.setdefault(key, {"iv": [], "sp": set(),
                                        "owner": owner})
            g["iv"].append((lo, hi))
            g["sp"].update((round(lo, 6), round(hi, 6)))
    out = []
    for (net, orient, coord), g in groups.items():
        iv = sorted(g["iv"])
        merged = []
        for lo, hi in iv:
            if merged and lo <= merged[-1][1] + eps:
                merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
            else:
                merged.append((lo, hi))
        sp = sorted(g["sp"])
        for lo, hi in merged:
            pts = [s for s in sp if lo - eps <= s <= hi + eps]
            if not pts or pts[0] > lo + eps:
                pts.insert(0, lo)
            if pts[-1] < hi - eps:
                pts.append(hi)
            chain = ([(coord, s) for s in pts] if orient == "v"
                     else [(s, coord) for s in pts])
            for a, b in zip(chain, chain[1:]):
                if abs(a[0] - b[0]) > eps or abs(a[1] - b[1]) > eps:
                    out.append(([a, b], net, g["owner"]))
    return out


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
    # v1.9.0 D1：门级图端口圆参与结点计数（端口分叉处出黑点）；模拟图
    # 不进此分支（端口位号由 port_names/PORT 既有口径管，零扰动）。
    if drawing.get("layout_kind") == "digital_gates":
        for port in drawing.get("ports") or []:
            k = (round(port["pos"][0], 3), round(port["pos"][1], 3))
            end_count[k] = end_count.get(k, 0) + 1
        # v1.11.0 S5：门端子处不画结点圆——引脚本身就是连接点，落在
        # 端子的"黑点"会被反相泡判据（E1/E2）误认成输入泡（FA 实测）。
        for blk in drawing.get("blocks", []):
            for tpos in blk.get("terminals", {}).values():
                k = (round(tpos[0], 3), round(tpos[1], 3))
                end_count.pop(k, None)
    dots = [k for k, cnt in sorted(end_count.items()) if cnt >= 3]
    # v1.13.0 EDA S1：电源 riser 落在轨中段的 T 型接头必须有点（RULE-4）。
    # junction_dots 只数 run 端点，中段 T 的接入点不在端点表里——显式补。
    for p in drawing.get("power_dots") or []:
        k = (round(p[0], 3), round(p[1], 3))
        if k not in dots:
            dots.append(k)
    return dots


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


def _rects_gap(box, rect):
    """两框净距（格）：不相交 ≥0 的间隙；相交为负的最小重叠深度。
    v1.7.8：兜底字典序的净距梯度 tiebreak 用。"""
    dx = max(rect[0] - box[2], box[0] - rect[2])
    dy = max(rect[1] - box[3], box[1] - rect[3])
    if dx < 0 and dy < 0:
        ov_x = min(box[2], rect[2]) - max(box[0], rect[0])
        ov_y = min(box[3], rect[3]) - max(box[1], rect[1])
        return -min(ov_x, ov_y)
    return max(dx, dy) if (dx > 0 and dy > 0) else max(dx, dy, 0.0)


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


def _pin_corridor(term, glyph_c, glyph_rect=None, half_band=0.21):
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

    v1.11.0 M5：C/E（D/S）端子压在字形 bbox **外**时，旧实现"向字形
    中心铺"会得到斜向分量 → 整条走廊被跳过（`if abs(dx)>EPS and
    abs(dy)>EPS: return None`）。Q₁ 的集电极 (4,2) 到 bbox 中心 (3,4)
    正是斜的，于是集电极竖线（符号笔画）在构造侧全盲——位号压上去
    也判绿。现在：端子在 bbox 外先投影到 bbox 最近的边界点，再按轴向
    铺走廊。斜端子（菱形桥臂）仍旧跳过。
    """
    tx, ty = float(term[0]), float(term[1])
    if glyph_rect is not None:
        gx0, gy0, gx1, gy1 = glyph_rect
        qx = min(max(tx, gx0), gx1)
        qy = min(max(ty, gy0), gy1)
        if abs(qx - tx) > EPS or abs(qy - ty) > EPS:
            glyph_c = (qx, qy)     # 端子在 bbox 外：走廊到最近边界点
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
def power_port_boxes(drawing):
    """电源/地端口字形墨迹盒（引擎坐标，y 向上）。

    GND = 三横线在锚点下方；VCC = 上箭头在锚点上方。标注盒与这些盒相交
    即"文字压符号墨迹"——G26 的 $V_{in}$ 压地符号就是此病（通用规则）。
    """
    out = []
    for pp in drawing.get("power_ports") or []:
        pos = pp.get("pos")
        if not pos:
            continue
        x, y = float(pos[0]), float(pos[1])
        kind = str(pp.get("kind") or "gnd").lower()
        if kind == "vcc":
            # 引擎 y 向下：VCC 箭头在锚点上方（y 减小）
            r = [x - 0.16, y - 0.52, x + 0.16, y - 0.02]
        else:
            # GND 三横在锚点下方（y 增大）；盒紧贴真实字形，避免把
            # 只是"靠近"的合法标签全局挤走。
            r = [x - 0.26, y + 0.02, x + 0.26, y + 0.52]
        out.append({"net": str(pp.get("net")), "kind": kind,
                    "x": x, "y": y, "rect": r})
    return out


def place_labels(drawing, spec=None, faults=None, dense_char_w=None):
    """输入 embed() 的共享坐标层，输出唯一的标签决定。

    返回 [Label]：{"owner", "kind": "des"|"val"|"port", "text"(TeX),
    "vis", "pos"(文本中心, 引擎坐标), "anchor"(面名), "box"(估计盒),
    "rotate"(度, 仅 faults 注入)}
    """
    spec = spec or {}
    faults = dict(faults or {})
    metrics = _label_metrics(spec, dense_char_w)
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
    # v1.12.0 des-anchor 回退：障碍盒必须与门侧实测墨迹同口径——
    # `_q_body_rect`（C/E 轴中点 ±0.56）会把盒整体偏到轴一侧，漏掉
    # B→C/E 的基极引线（G18 QP 实测墨迹 x[1.85,4.15]，body 盒 x[3.44,4.56]），
    # 他人标签（C1 的 10µF）因此被放进真墨迹区、门侧 label-on-glyph 14% 红。
    # 位号锚点/选面仍用 `_q_body_rect`（见下方 face_rect），障碍用 `_glyph_rect`。
    glyph_obstacles = [_glyph_rect(b) for b in blocks
                       if b.get("type") in ("Q", "M", "J")]
    # v1.7.8：U 型运放的字形墨迹此前构造侧**全盲**（_glyph_rect 只管
    # Q/M/J）——门侧 label-on-glyph 用 sidecar 实测三角框判红，实测墨迹
    # ⊆ 分配框（G19 三运放、G24/G26 各一，仿射换算逐一对账），故障碍盒
    # = 分配框本身，不加 pad。G24 的 Cs/R1 55%/14%、G19 的 Vin1 32%
    # 压三角均此根因。
    # v1.11.0 S12（v1.12.0 des-anchor）：U 的障碍盒改成**画出的三角形**
    # 估计（±0.45,±0.55），不再用 3×4 分配区。分配区含 B..out 引脚跨距，
    # 拿它当障碍会把 U 位号赶离运放本体（G8/G9/G19/G20/G26 的 U1/U3 实测
    # 1.48–1.56 格，且常贴到 Rf/R1a/R2 上）。block_rects 仍管边框标签。
    glyph_obstacles.extend(_u_glyph_rect(b) for b in blocks
                           if b.get("type") == "U")
    # B21-5 修补：矩形块（IC/BLOCK）本体也是标签硬障碍。桌面标签骑在块
    # 边框上会读成乱码（G25 的 10μF 一度压在 IC 下边框）。
    # v1.7.8：扩到**全部画矩形边框的块族**（门/DFF/计数器/数字块/Block/
    # Sum）——label-on-border 门判据对账的是 sidecar block_borders（全部
    # 画出来的边框），构造侧只报 IC/BLOCK 时滑位候选会把标签送上门块
    # 边框（L2 的 EN1/EN2 骑框回归即此）。菱形受控源/晶体管无矩形边框，
    # 不在此列。
    _RECT_DRAWN = frozenset((
        "IC", "BLOCK", "BLOCK_", "Block", "SUM", "Sum",
        "AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER",
        "TRI", "DFF", "COUNTER", "MUX", "DLATCH", "DLatch", "TFF", "RS",
        "JKFF", "DEC", "ENC", "HA", "FA", "SRG", "RAM", "MEM"))
    block_rects = [_rect_xy(b["rect"]) for b in blocks
                   if str(b.get("type")).upper() in _RECT_DRAWN]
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
            cor = _pin_corridor(t, glyph_c, glyph_rect=g)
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
    # v1.7.8：块障碍 = **画出来的墨迹范围**估计，不是分配区 rect——分配区
    # 含 B..out 引脚跨距（U 的运放分配区是画出来的三角形两倍大），拿它当
    # 障碍会把贴着符号的合法净位全部判脏（过度驱赶 → G19 的 detached
    # 回归、G24 的 Cs 被逼上 U1）。估径与 tikz_emit painter 的实际字形
    # 同源（Q/M/J ±0.55；U 三角 ±(0.45,0.55)；E/F/H 菱形 ±0.45；其余块
    # 的 rect 就是画出的边框）。
    for b in blocks:
        btype = str(b.get("type") or "").upper()
        r = _rect_xy(b["rect"])
        tset = b.get("terminals", {})
        pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
        bc = _rect_center(b["rect"])
        if pair:
            bc = (sum(p[0] for p in pair) / len(pair),
                  sum(p[1] for p in pair) / len(pair))
        if btype in ("Q", "M", "J"):
            rr = (bc[0] - 0.55, bc[1] - 0.55, bc[0] + 0.55, bc[1] + 0.55)
        elif btype == "U":
            rr = (bc[0] - 0.85, bc[1] - 0.70,
                  bc[0] + 0.85, bc[1] + 0.70)
        elif btype in ("E", "F", "H", "G"):
            rr = (bc[0] - 0.45, bc[1] - 0.45, bc[0] + 0.45, bc[1] + 0.45)
        else:
            rr = r
        nb_bodies.append((rr, str(b["name"])))
    frame = _frame(drawing, devices, blocks, segs)
    # v1.12.0 des-anchor：位号必须贴**所属符号的画出本体**（不是分配区）。
    # 运放=三角估计盒；Q/M/J=圆/条本体；其余块=画出的矩形；两端件=本体。
    anchor_body_of = {}
    for d in devices:
        anchor_body_of[str(d["name"])] = _rect_xy(d["body_rect"])
    for b in blocks:
        _bt = str(b.get("type") or "").upper()
        _nm = str(b["name"])
        if _bt in ("Q", "M", "J"):
            anchor_body_of[_nm] = _q_body_rect(b)
        elif _bt == "U":
            anchor_body_of[_nm] = _u_glyph_rect(b)
        else:
            anchor_body_of[_nm] = _rect_xy(b["rect"])
    DES_ANCHOR_MAX = 1.2       # 格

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
                # v1.7.8 A2：核心区 = 估计盒**外扩 0.05 格**。旧口径（15%
                # 内缩再外扩 0.06）净效果 ≈ "整盒 ±0.018 格"——估计盒比
                # 渲染字形窄（glyph bearing/下标伸出），线擦渲染字缘
                # 0.4~0.5pt 时估计盒看不见（G15 −6V / G4 100mV / G5 10kΩ /
                # G6 20kΩ / G26 100kΩ 的构造侧盲区同根）。0.05 格 ≈
                # 1.25pt(.scale1)~0.88pt(scale0.62)，覆盖渲染伸出量 +
                # 门侧 1.0pt 内缩 − INTERIOR_EPS 的有效判定（0.4pt）。
                _pad = 0.05
                _ix0 = box[0] - _pad
                _iy0 = box[1] - _pad
                _ix1 = box[2] + _pad
                _iy1 = box[3] + _pad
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
        """repick 用：只拦几何门真能判到的硬伤（压线/压标签/压他人本体/
        出画布/压字形/压块框）。R25（距本体中心）是引擎侧估计，几何门
        不判；repick 若按它拦，会把"视觉上没问题但估计盒偏大"的净面判
        死，逼回压线面（G25 的 VCC/C1 即此）。
        v1.7.8：r13（压他人本体）**必须拦**——旧注释"几何门不判"是
        v1.7.4 的口径，A1 label-on-glyph 起门侧就用 body_rect/墨迹框判
        他人本体了（G19 的 Vin2 经 repick 落进 Vin1 墨迹 100% 即此放行）。"""
        r26, r_band, _r25, r12, r13, _r27 = lint_state(box, owner)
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
        _bad = dict(r26=r26, r_band=r_band, r12=r12, r13=r13,
                    frame=frame_v, glyph=glyph, on_block=on_block)
        if os.environ.get("SCH_LABELS_DEBUG") and str(owner) in ("RC", "G1") \
                and any(_bad.values()) and os.environ.get("SCH_LABELS_DEBUG") == "2":
            sys.stderr.write("DBG gate_free %s %r %s\n"
                             % (owner, [round(v, 2) for v in box],
                                {k: v for k, v in _bad.items() if v}))
        return not (r26 or r_band or r12 or r13 or frame_v or glyph
                    or on_block)

    def hard_free(box, owner, own_block=None):
        """标签合法化器专用：只拦硬伤（r_band 是"字贴线"软旗，见 acceptable
        的同一裁定——贴线但核心区干净比叠字可读得多）。"""
        r26, _r_band, _r25, r12, r13, _r27 = lint_state(box, owner)
        frame_v = frame is not None and (box[0] < frame[0]
                                         or box[1] < frame[1]
                                         or box[2] > frame[2]
                                         or box[3] > frame[3])
        glyph = any(_boxes_overlap(box, g) for g in glyph_obstacles
                    if own_block is None or g != own_block)
        on_block = any(_boxes_overlap(box, [r[0] - 0.06, r[1] - 0.06,
                                            r[2] + 0.06, r[3] + 0.06])
                       for r in block_rects)
        return not (r26 or r12 or r13 or frame_v or glyph or on_block)

    def acceptable(box, owner, own_block=None, soft_r27=False):
        """lint 全净 + 不出画布 + 不压三端字形（pick 的净面判据）。

        v1.7.4：r_band（0.12 贴带）不再阻断 acceptable——贴带但核心区
        干净的面是"字贴线"级（肉眼可读），比兜底逼出来的真穿越面优；
        phase-0 仍会优先完全净面（见 pick）。

        v1.11.0 M5：soft_r27——电源（V/VAC/I）的标签天然贴符号，R27 的
        "最近/次近本体中心距差"会把自己本体算成最近邻而恒红（VCC 的
        right 面距自身中心 1.09 格、距 R2 1.35 格，差 0.26 < 0.6），把
        标签逼到"符号上方"、视觉上贴着邻支路（CE 的 VCC 12V 贴着 R2
        即此）。R27 在产品 lint 里是 info 级，电源标签按"贴符号"优先，
        此处只对它放开 r27，不碰任何阈值。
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
        _r27 = r27 if (metrics[2] >= _FS_CM - 1e-9 and not soft_r27) else False
        return not (r26 or r25 or r12 or r13 or _r27 or frame_v or glyph
                    or on_block)

    _SLIDE = 0.35    # v1.7.8：切向滑位（格）
    _M_SLIDE = 0.08  # v1.7.8：微滑位（格）——冻结面的最小位移档
    _SLIDE_PAD = 0.06  # v1.7.8：邻居本体净距（格）= 门侧 gap 条款同值

    def _slide_cands(order, bc, rect, text, wide=False):
        """候选 = **三梯队**：tier-0 = 8 基础面（v1.7.7 口径，slide=0），
        tier-1 = 滑位（微滑 ±0.08/±0.16 先于大滑 ±0.35/±0.7——冻结面的
        微调优先于大幅让位），tier-2 = 径向外移（仅左/右/斜角面——
        above/below 的径向档已在 tier-1）。

        tier-2 的存在理由：label_gap 0.02~0.04 的贴脸图（G20/G25）里，
        成对标签的渲染字形比估计盒宽（G25 VCC des 估 0.61 格、渲染约
        0.75），停在基位就是门侧 pair on-body 红；左/右/斜角面此前的
        滑位只有切向，没有"往外让"的档。径向档取 0.35/0.7 两步（与
        tier-1 大滑同幅）；**1.0 格不设档**——外移 1.0 后标注中心距本体
        中心普遍越过 R25_MAX 1.4、距引脚锚点常越过 detached 1.5
        （G25 VCC 实测 1.60），候选必被 r26/r25 拦死，是死档。

        梯队结构保证：v1.7.7 里 phase-0/1 干净的基础面决策逐字节保留
        （G12 位号冻结依此）；滑位/径向档只在基础面全脏时入场。
        返回 [(face, dx, dy, box, tier)]，tier-0 在前。
        """
        base = _face_boxes(bc, rect, text, wide=wide, metrics=metrics,
                           gap=gap)

        def sh(b, dx, dy):
            return [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]

        out = []
        for face in order:
            if face not in base:
                continue
            b = base[face]
            out.append((face, 0.0, 0.0, list(b), 0))
        for face in order:
            if face not in base:
                continue
            b = base[face]
            # 微滑先行（冻结面被门级硬旗拒时的最小位移档）
            for ms in (_M_SLIDE, -_M_SLIDE, 2 * _M_SLIDE, -2 * _M_SLIDE):
                out.append((face, ms, 0.0, sh(b, ms, 0), 1))
                out.append((face, 0.0, ms, sh(b, 0, ms), 1))
            if face in ("above", "below"):
                sgn = -1.0 if face == "above" else 1.0    # 径向 = 远离本体
                for s in (_SLIDE, -_SLIDE):
                    out.append((face, s, 0.0, sh(b, s, 0), 1))
                for k in (1, 2):
                    out.append((face, 0.0, sgn * _SLIDE * k,
                                sh(b, 0, sgn * _SLIDE * k), 1))
            elif face in ("left", "right"):
                for s in (_SLIDE, -_SLIDE):
                    out.append((face, 0.0, s, sh(b, 0, s), 1))
            else:
                sx = 1.0 if "right" in face else -1.0
                sy = -1.0 if "above" in face else 1.0
                out.append((face, sx * _SLIDE, 0.0,
                            sh(b, sx * _SLIDE, 0), 1))
                out.append((face, 0.0, sy * _SLIDE,
                            sh(b, 0, sy * _SLIDE), 1))
        # tier-2：径向外移（左/右/斜角面缺"往外让"档；above/below 的
        # 径向档已在 tier-1 k=1,2，不重复出候选）
        for face in order:
            if face not in base or face in ("above", "below"):
                continue
            b = base[face]
            if face in ("left", "right"):
                s = 1.0 if face == "right" else -1.0
                for k in (1, 2):
                    out.append((face, s * _SLIDE * k, 0.0,
                                sh(b, s * _SLIDE * k, 0.0), 2))
            else:
                sx = 1.0 if "right" in face else -1.0
                sy = -1.0 if "above" in face else 1.0
                for k in (1, 2):
                    out.append((face, sx * _SLIDE * k, sy * _SLIDE * k,
                                sh(b, sx * _SLIDE * k, sy * _SLIDE * k), 2))
        # 注：曾试验 tier-3 对角微滑双轴组合档（±0.16,±0.16），G25 的 R1
        # 实测净负收益——构造旗更优的擦线位渲染更差（发丝区构造旗与门侧
        # 真框口径不可换算），已回退。候选空间扩到擦线区只会给兜底更多
        # "旗上更好、渲染更差"的选项。
        return out

    def pick(owner, bc, rect, text, order, exclude_faces=(), wide=False,
             own_block=None, soft_r27=False):
        """按面优先级选首个"lint 全净"候选；全不净才按 lint 严重度择少。

        兜底字典序 = (R26, R13, 压符号字形, R12, 出画布, R_nb, R27,
        R25, -分, 优先级)——blocker 让位优先，必红/硬伤旗（R26/R13/
        压符号字形/R12/出画布）居中，质量软旗（R27/R25，非门 E finding）
        最后。
        v1.7.8：R13（压他人符号本体）与压符号字形（glyph，Q/M/J 墨迹盒
        + U 分配框——两者都是门侧 label-on-glyph 的红源）先于 R12
        （标签互压）——压符号对读图的伤害大于标签相触，且 R12 是 0.225
        pad 的**估计口径**（真实字形未必叠，门侧 label-overlap 用 2px
        真字形），先避符号不会把红从 glyph 换成 overlap（G18/G19/G24
        根因：旧序把"盖运放三角"排成了比"两标签挨着"更优，且构造侧
        对 U 型全盲）。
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
        # v1.7.8：候选从 8 面 ×1 扩 **8 面 × (0, ±0.35 切向滑位)**——稠密图
        # 8 槽全脏时（G24 的 Cs：U1 贴脸）沿面切向滑半格常出净位；face 主
        # 序、slide=0 优先，净图布局逐字节不变。
        # v1.7.8：候选分两梯队——**tier-0（8 基础面）先走完 phases 0/1**，
        # 全脏才进 **tier-1（滑位）**。梯队内 phase-0 仍追加 r_band/邻居
        # 软旗（0.06 格 padded，与门侧 gap 条款同值）。这样 v1.7.7 的
        # phase-0/1 干净决策逐字节保留，滑位只在稠密图入场。
        slide_cands = _slide_cands(order, bc, rect, text, wide=wide)
        # v1.7.8：单标签流只用 tier-0/1（tier-2 径向档是成对标签的
        # "往外让"专档——单标签的让位由 r13 提序承担，候选空间不扩，
        # 干净图的兜底决策逐字节保留）。
        _tier0 = [c for c in slide_cands if c[4] == 0]
        _tier1 = [c for c in slide_cands if c[4] == 1]
        _n_t0 = len(_tier0)
        for phase in (0, 1):
            for _tier_list, _rank_off in ((_tier0, 0), (_tier1, _n_t0)):
                for rank0, (face, _sdx, _sdy, box, _tier) in \
                        enumerate(_tier_list):
                    if face in exclude_faces:
                        continue
                    rank = _rank_off + rank0
                    _ab = anchor_body_of.get(owner)
                    _anchor_bad = (_is_designator(owner) and _ab is not None
                                   and _rects_gap(box, _ab) > DES_ANCHOR_MAX)
                    ok = acceptable(box, owner, own_block, soft_r27) \
                        and not _anchor_bad
                    if ok and phase == 0:
                        # v1.7.4：phase-0 追加 r_band（0.12 贴带）与邻居
                        # body 软旗——完全净面存在时优先；全无净面才退
                        # phase-1 接受"贴带但核心区干净"的面（G25 的
                        # R1 10kΩ）。v1.7.8：邻居 body 检查 0.06 格
                        # padded（与门侧 gap 条款同值）。
                        if any(_boxes_overlap(
                                box, [r[0] - _SLIDE_PAD, r[1] - _SLIDE_PAD,
                                      r[2] + _SLIDE_PAD, r[3] + _SLIDE_PAD])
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
                    # v1.7.1 A-fix：邻居 body 软旗（欧式符号盒边咬邻居标签）
                    # ——兜底字典序里排在压三端字形之后、R27 之前。
                    # v1.7.8：0.06 格 padded（与门侧 gap 条款同值）。
                    r_nb = any(_boxes_overlap(
                        box, [r[0] - _SLIDE_PAD, r[1] - _SLIDE_PAD,
                              r[2] + _SLIDE_PAD, r[3] + _SLIDE_PAD])
                        for r, own in nb_bodies if own != owner)
                    # on_block 排最前：压块边框是几何门的 blocker。
                    # v1.7.1 A-fix：r25/r27 是质量软旗；r13/r_nb 渲染必红。
                    # v1.7.8：二值旗同态的候选按**对邻居本体的净距**排序
                    #（-gap，格）——梯度 tiebreak 不改任何阈值。
                    _gap_c = min((_rects_gap(box, r) for r, own in nb_bodies
                                  if own != owner), default=9.9)
                    cand = (int(on_block), int(r26), int(r13),
                            int(glyph), int(_anchor_bad), int(r12),
                            int(r_band), int(frame_v),
                            int(r_nb), int(r27), int(r25), -sc, -_gap_c,
                            rank)
                    if _DEBUG_PICK:
                        print("      cand %-5s %-12s %s box=%s" %
                              (owner, face, cand[:-2],
                               [round(v, 2) for v in box]))
                    if best is None or cand < best[0]:
                        best = (cand, box, face)
        if _DEBUG_PICK:
            print("    [pick %s/%s] FALLBACK -> %s" % (owner, text, best[2]))
        if best is None:
            # 防御：排除面 + 单面序（如端口名只有 left/right 一个方向）时
            # 候选可能被全部排除——回退到未排除的首个基础面，绝不返回
            # None（重选路径不允许因"无候选"崩溃）。
            for face in order:
                if face in exclude_faces or face not in cands:
                    continue
                return list(cands[face]), face
            return list(cands[order[0]]), order[0]
        _cand, box, face = best
        return box, face

    # ---- v1.7.8 A4：des+val 成对同面选面 ----
    # 教材口径：位号与数值永远成组出现在同一侧（同面叠放：位号内环贴
    # 本体、数值外环）。旧流程 des 先 pick、val 排除 des 面再 pick——
    # 分居两侧是构造出来的（G14 的 RC₁ 右 / 3.3kΩ 左）。判据
    # label-pair-split 量配对关系，构造侧必须成对决策。
    # v1.13.0 S1：对内间距改**物理契约** 0.28×字号(pt) → 格。
    # 旧 0.03 格在 cell 0.79 的图上只剩 0.24mm（10pt 字高 3.5mm）→ 必压
    # （P3 三对 des|val 相压）；而 0.12 格在大 cell 图上又会把配对推散到
    # label-pair-split 阈值外（13 张红）。TikZ 通道 1 格 = 1cm，最终
    # \scalebox 对文字与几何同倍缩放、比值不变，故 cell_pt = 28.35；
    # spec.cell_cm 若已知（mpl 通道回填）则按其换算。
    _font_pt = float((spec or {}).get("label_pt") or 10.0)
    _cell_pt = 28.35 * float((spec or {}).get("cell_cm") or 1.0)
    _PAIR_GAP = PAIR_GAP_PT * _font_pt / _cell_pt
    # v1.13.0 S1：电源符号（V/VAC/I）沿用旧 0.03 格间距——它的"贴符号
    # ≤1.2 格"预算（label_rule 的 power_label_distance）就是按 0.03 标定的，
    # 物理契约会把外侧 val 再外推 ~0.07 格而越界（ce_divider_bias VCC.val
    # 1.213）；数值型器件（模板里的电容/电阻）仍走物理契约，P3 的三对
    # des|val 相压正是靠它治好的。
    _PAIR_GAP_SRC = 0.03
    _src_names = {str(d.get("name")) for d in (drawing.get("devices") or [])
                  if str(d.get("type") or "").upper() in ("V", "VAC", "I")}
    _PAIR_OWN_PAD = 0.12    # own-body 判定 pad（格）：渲染字形比估计盒宽
                            # （G25 VCC des 估 0.61 渲染约 0.75，两侧各探出
                            # ~0.07），label_gap 0.02~0.04 的贴脸基位在门侧
                            # pair 判据③（相交即红，无阈值）必红。pad 取
                            # 0.12 = _match_b20l 的 0.12 格同款量级；全量
                            # spec 仅 G20（0.04）/G25（0.02）的 label_gap 低
                            # 于它，其余图基位 gap≥0.20 不受影响。

    def _pair_box(face, dbox, vbox, g=None):
        """val 外环盒：锚定**滑移后的 des 盒**外侧（above/above-*：数值在
        位号上方；below/below-*：下方；left/right：位号正下方）。锚 des
        而非 val 自身基位——切向滑位时 val 跟随 des，堆叠关系不散。"""
        h_v = (metrics or (_CHAR_W, _WIDE_W, _FS_CM))[2]
        h_v = vbox[3] - vbox[1]          # val 自身高（wide 盒）
        g = _PAIR_GAP if g is None else g
        x0v, _, x1v, _ = vbox
        if face in ("above", "above-right", "above-left"):
            return [x0v, dbox[1] - g - h_v, x1v, dbox[1] - g]
        return [x0v, dbox[3] + g, x1v, dbox[3] + g + h_v]

    def _pick_pair(owner, bc, rect, des, val, order, own_block=None,
                   prefer_face=None, exclude_faces=(), soft_r27=False):
        """成对 pick：返回 (des 盒, val 盒, face)。

        两阶段与 pick 同构。兜底字典序对**两盒的 flag 取或**（任一盒触发
        即该面记 1），序与 pick 完全同构：(on_block, own_body, r26, r13,
        glyph, r12, r_band, frame_v, r_nb, r27, r25, -sc, rank)——
        label-on-glyph 的让位由 r13/glyph/r_nb（压他人本体与符号墨迹）
        承担，且成对评分后"分居两侧"不再是一个可选解。v1.7.8：r13 与
        glyph（Q/M/J 墨迹盒 + U 分配框）先于 r12（与 pick 同步——压
        他人符号比标签相触伤读图，见 pick docstring）。
        """
        d_cands = _face_boxes(bc, rect, des, metrics=metrics, gap=gap)
        _g_pair = _PAIR_GAP_SRC if owner in _src_names else _PAIR_GAP
        v_cands = _face_boxes(bc, rect, val, wide=True, metrics=metrics,
                              gap=gap)
        # v1.7.8 A4：自家本体盒（des/val 压自家符号 = label-pair-split ③
        # 的红源，构造侧必须避开；acceptable 的 r13 只管他人本体）。
        # v1.7.8：判定用 **pad 0.12 的外扩盒**——渲染字形比估计盒宽
        # （G25 VCC des 基位 gap 0.02，构造估计不叠、渲染压入即红）；
        # prefer_face 冻结路径与两阶段统一拦（旧版只有 phase-0 查、
        # prefer_face 与 phase-1 都不看 own-body，微滑压进本体照样被
        # 接受——G20 的 Vin/R1/C2 与 G25 的 VCC 即此根因）。
        own_rect = own_rect_of.get(owner)
        _own_pad_rect = None
        if own_rect is not None:
            _own_pad_rect = [own_rect[0] - _PAIR_OWN_PAD,
                             own_rect[1] - _PAIR_OWN_PAD,
                             own_rect[2] + _PAIR_OWN_PAD,
                             own_rect[3] + _PAIR_OWN_PAD]
        _d_slides_all = _slide_cands(_FACE_ORDER_BASE, bc, rect, des,
                                     wide=False)
        if prefer_face and prefer_face in d_cands:
            # v1.7.8 A4：prefer_face = spec.des_faces 冻结面（G12 已签字
            # 金标准——"7 个位号一个都不许动"）。其成对候选按 slide 档位
            # 升序逐个试（slide-0 → 微滑 → 大滑）：门级硬旗全零
            # (on_block/own_body/r26/r12/r13/frame/glyph/r_nb) 即采用——
            # r27/r25/r_band 是质量旗，不配推翻冻结；全档都有硬旗才落回
            # 整对让位（位移进 label-moves.json，>0.5 格附理由）。
            _pf_cands = []
            for (face, sdx, sdy, dbox, tier) in _d_slides_all:
                if face != prefer_face:
                    continue
                vbox = _pair_box(face, dbox,
                                 [v_cands[face][0] + sdx,
                                  v_cands[face][1] + sdy,
                                  v_cands[face][2] + sdx,
                                  v_cands[face][3] + sdy], _g_pair)
                _pf_cands.append((tier, abs(sdx) + abs(sdy), dbox, vbox,
                                  face))
            _pf_cands.sort(key=lambda c: (c[0], c[1]))
            for _tier, _msum, _pf_d, _pf_v, _pf_face in _pf_cands:
                _pf_flags = []
                for _bx in (_pf_d, _pf_v):
                    _r26, _rb, _r25, _r12, _r13, _r27 = lint_state(_bx, owner)
                    _frame_v = frame is not None and \
                        (_bx[0] < frame[0] or _bx[1] < frame[1]
                         or _bx[2] > frame[2] or _bx[3] > frame[3])
                    _glyph = any(_boxes_overlap(_bx, g)
                                 for g in glyph_obstacles
                                 if own_block is None or g != own_block)
                    _on_block = any(_boxes_overlap(
                        _bx, [r[0] - 0.06, r[1] - 0.06,
                              r[2] + 0.06, r[3] + 0.06]) for r in block_rects)
                    _r_nb = any(_boxes_overlap(
                        _bx, [r[0] - _SLIDE_PAD, r[1] - _SLIDE_PAD,
                              r[2] + _SLIDE_PAD, r[3] + _SLIDE_PAD])
                        for r, own in nb_bodies if own != owner)
                    _pf_own = _own_pad_rect is not None and \
                        _boxes_overlap(_bx, _own_pad_rect)
                    _pf_flags.append((_on_block, _pf_own, _r26, _r12, _r13,
                                      _frame_v, _glyph, _r_nb))
                if not any(any(_f) for _f in _pf_flags):
                    return _pf_d, _pf_v, _pf_face
            order = (prefer_face,) + tuple(f for f in order
                                           if f != prefer_face)
        order = tuple(f for f in order if f not in exclude_faces)
        # own_rect/_own_pad_rect 已在 prefer_face 之前算好（冻结路径与
        # 两阶段共用同一 own-body pad 口径，见上）
        nb_pad = [(_rect_xy(r)[0] - _PAIR_GAP, _rect_xy(r)[1] - _PAIR_GAP,
                   _rect_xy(r)[2] + _PAIR_GAP, _rect_xy(r)[3] + _PAIR_GAP,
                   own) for r, own in nb_bodies]
        d_slides = _slide_cands(order, bc, rect, des, wide=False)
        _t0 = [c for c in d_slides if c[4] == 0]
        _t1 = [c for c in d_slides if c[4] == 1]
        _t2 = [c for c in d_slides if c[4] == 2]
        _n0 = len(_t0)
        _n1 = len(_t1)
        _n2 = len(_t2)
        best = None
        for phase in (0, 1):
            for _tl, _off in ((_t0, 0), (_t1, _n0), (_t2, _n0 + _n1)):
                for rank0, (face, sdx, sdy, dbox, _tier) in enumerate(_tl):
                    rank = _off + rank0
                    vbox = _pair_box(face, dbox,
                                     [v_cands[face][0] + sdx,
                                      v_cands[face][1] + sdy,
                                      v_cands[face][2] + sdx,
                                      v_cands[face][3] + sdy], _g_pair)
                    _own_hit = _own_pad_rect is not None and \
                        any(_boxes_overlap(b, _own_pad_rect)
                            for b in (dbox, vbox))
                    _ab = anchor_body_of.get(owner)
                    _anchor_bad = (_is_designator(owner) and _ab is not None
                                   and _rects_gap(dbox, _ab) > DES_ANCHOR_MAX)
                    ok = ((not _own_hit) and not _anchor_bad
                          and acceptable(dbox, owner, own_block, soft_r27)
                          and acceptable(vbox, owner, own_block, soft_r27))
                    if ok and phase == 0:
                        # 0.06 格 pad 的邻居本体净面（G3 的 50kΩ 距 C1 本体
                        # 1.3pt 的贴邻形态：pad-0 不拦、渲染侧肉眼已读成
                        # "数属于别人"）；自家本体净面已并入上面的 _own_hit
                        if any(_boxes_overlap(b, r[:4]) for b in (dbox, vbox)
                               for r in nb_pad if r[4] != owner):
                            ok = False
                        else:
                            _f1 = lint_state(dbox, owner)
                            _f2 = lint_state(vbox, owner)
                            if _f1[1] or _f2[1]:     # r_band 贴带软旗
                                ok = False
                    if ok:
                        return dbox, vbox, face
                    any_on_block = any_r26 = any_r12 = any_r13 = False
                    any_band = any_frame = any_glyph = any_r27 = any_r25 = \
                        False
                    any_own_body = False
                    for bx in (dbox, vbox):
                        r26, r_band, r25, r12, r13, r27 = \
                            lint_state(bx, owner)
                        frame_v = frame is not None and \
                            (bx[0] < frame[0] or bx[1] < frame[1]
                             or bx[2] > frame[2] or bx[3] > frame[3])
                        glyph = any(_boxes_overlap(bx, g)
                                    for g in glyph_obstacles
                                    if own_block is None or g != own_block)
                        on_block = any(_boxes_overlap(
                            bx, [r[0] - 0.06, r[1] - 0.06,
                                 r[2] + 0.06, r[3] + 0.06])
                            for r in block_rects)
                        # 注：曾试验 r26 发丝级降级（穿透 <0.02 格改软旗），
                        # G25 的 R1 实测净负收益（绿位被另一条渲染更差的
                        # 擦线位顶掉）——已回退。构造的 0.05 格核心 pad 与
                        # 门侧真框口径在发丝区不可换算，硬旗是唯一稳态。
                        any_r26 = any_r26 or r26
                        any_band = any_band or r_band
                        any_r12 = any_r12 or r12
                        any_r13 = any_r13 or r13
                        any_r25 = any_r25 or r25
                        any_r27 = any_r27 or r27
                        any_frame = any_frame or frame_v
                        any_glyph = any_glyph or glyph
                        any_on_block = any_on_block or on_block
                        if _own_pad_rect is not None and \
                                _boxes_overlap(bx, _own_pad_rect):
                            any_own_body = True
                    sc, _hard = ctx.score([dbox, vbox], owner=None)
                    r_nb = any(_boxes_overlap(b, r[:4]) for b in (dbox, vbox)
                               for r in nb_pad if r[4] != owner)
                    # v1.7.8：同旗候选按两盒对邻居本体的最小净距排序（梯度）
                    _gap_c = min((_rects_gap(b, (r[0], r[1], r[2], r[3]))
                                  for b in (dbox, vbox)
                                  for r in nb_pad if r[4] != owner),
                                 default=9.9)
                    cand = (int(any_on_block), int(any_own_body),
                            int(any_r26), int(any_r13), int(any_glyph),
                            int(_anchor_bad), int(any_r12),
                            int(any_band), int(any_frame),
                            int(r_nb), int(any_r27), int(any_r25), -sc,
                            -_gap_c, rank)
                    if _DEBUG_PICK:
                        print("      pair %-5s %-12s %s d=%s v=%s" %
                              (owner, face, cand[:-2],
                               [round(v, 2) for v in dbox],
                               [round(v, 2) for v in vbox]))
                    if best is None or cand < best[0]:
                        best = (cand, dbox, vbox, face)
        if _DEBUG_PICK:
            print("    [pick_pair %s/%s|%s] FALLBACK -> %s"
                  % (owner, des, val, best[3]))
        return best[1], best[2], best[3]

    def emit(owner, kind, text, box, face, rotate=0.0, repick=None,
             size_scale=None):
        entry = {"owner": owner, "kind": kind, "text": text,
                 "vis": vis_text(text),
                 "pos": ((box[0] + box[2]) / 2.0, (box[1] + box[3]) / 2.0),
                 "anchor": face, "box": list(box)}
        if rotate:
            entry["rotate"] = rotate
        if size_scale:
            entry["size_scale"] = float(size_scale)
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
        # v1.11.0 M5：电源（V/VAC/I）标签优先贴符号侧面，R27 对它放开
        # （R27 是 info 级质量旗，见 acceptable 注释）。
        _soft27 = str(dev.get("type") or "").upper() in ("V", "VAC", "I")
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
                if hard or not acceptable(dbox, name, soft_r27=_soft27):
                    dbox, face = pick(name, bc, rect, des, _FACE_ORDER_BASE,
                                      soft_r27=_soft27)
                else:
                    face = "diag"
                emit(name, "des", des, dbox, face, rotate=rotate,
                     repick={"owner": name, "bc": bc, "rect": rect,
                             "text": des, "order": _FACE_ORDER_BASE,
                             "soft_r27": _soft27})
                if val:
                    vbox = _est_box(mid[0] + nx * 1.05, mid[1] + ny * 1.05,
                                    val, metrics=metrics)
                    _sc, hard = ctx.score([vbox], owner=None)
                    if hard or not acceptable(vbox, name, soft_r27=_soft27):
                        vbox, face = pick(name, bc, rect, val,
                                          _FACE_ORDER_BASE, wide=True,
                                          soft_r27=_soft27)
                    else:
                        face = "diag"
                    emit(name, "val", val, vbox, face,
                         repick={"owner": name, "bc": bc, "rect": rect,
                                 "text": val, "order": _FACE_ORDER_BASE,
                                 "wide": True, "soft_r27": _soft27})
            continue
        if not suppress:
            order = _VERT_ORDER if not diagonal and \
                abs(pins[0][0] - pins[1][0]) <= EPS else _HORZ_ORDER
            # v1.7.8 A4：des+val 成对同面叠放（位号内环、数值外环）。
            # 先按旧单标签口径取位号首选面作为 prefer_face——成对选面在
            # 该面可行时位号位置与 v1.7.7 逐字节一致（G12 位号冻结约束）；
            # 不可行才整对让位（位移进 label-moves.json）。
            _d0, f0 = pick(name, bc, rect, des, order, soft_r27=_soft27)
            # v1.7.8 A4：spec.des_faces 逐字冻结位号面（G12 已签字金标准
            # ——任务书"7 个位号一个都不许动"）。声明的面优先于 f0。
            f_prefer = (spec.get("des_faces") or {}).get(name) or f0
            if val:
                dbox, vbox, face = _pick_pair(name, bc, rect, des, val,
                                              order, prefer_face=f_prefer,
                                              soft_r27=_soft27)
                # v1.7.8 A4：成对标签的 repick = **整对重选**（拆对重选单个
                # 会把 pair-split 重新引入）——_try_repick 检测 "pair" 后走
                # _try_repick_pair。
                emit(name, "des", des, dbox, face, rotate=rotate,
                     repick={"owner": name, "bc": bc, "rect": rect,
                             "text": des, "order": order, "pair": True,
                             "soft_r27": _soft27})
                emit(name, "val", val, vbox, face,
                     repick={"owner": name, "bc": bc, "rect": rect,
                             "text": val, "order": order, "wide": True,
                             "pair": True, "soft_r27": _soft27})
            else:
                box, face = _d0, f0
                emit(name, "des", des, box, face, rotate=rotate,
                     repick={"owner": name, "bc": bc, "rect": rect,
                             "text": des, "order": order,
                             "soft_r27": _soft27})

    # ---- 2. 块（Q/M/J/U/门/IC/Block/Sum——同一个 4 面评分）----
    for blk in blocks:
        name = str(blk["name"])
        rect = _rect_xy(blk["rect"])
        btype = blk.get("type")
        bc = _rect_center(blk["rect"])
        face_rect = rect
        if btype in ("Q", "M", "J"):
            pair = [blk.get("terminals", {}).get(k)
                    for k in (("C", "E") if btype == "Q" else ("D", "S"))]
            pair = [p for p in pair if p]
            if pair:
                bc = (sum(p[0] for p in pair) / len(pair),
                      sum(p[1] for p in pair) / len(pair))
            # 位号选面以**画出本体**（C/E 轴中点 ±0.56 的圆/条）为基准；
            # _glyph_rect 含 B→C/E 的基极引线，拿它当 face_rect 会把
            # "left" 面推到基极引线末端（G3 的 Q1 实测离本体 2.09 格）。
            face_rect = _q_body_rect(blk)
        elif btype == "U":
            # v1.12.0 des-anchor：位号候选面以**三角形墨迹**为基准，
            # 不用 3×4 分配区，保证位号贴所属运放本体。
            face_rect = _u_glyph_rect(blk)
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
        # v1.15.0 A1/R35：digital_seq 的 DFF 必须在块内写四个脚名
        # （d/clk/q/qn），与 blocks[].ports 同名同数；门级图元不适用。
        if drawing.get("layout_kind") == "digital_seq" \
                and str(btype or "").upper() == "DFF":
            _midx = (rect[0] + rect[2]) / 2.0
            _midy = (rect[1] + rect[3]) / 2.0
            for _pin, _tp in (blk.get("terminals") or {}).items():
                _ptxt = "$\\mathrm{%s}$" % _pin
                _inset = 0.55 if _tp[0] <= _midx else -0.55
                # 上下行各向块心收 0.08 格：避免块边框横线穿过字形墨迹（I34）
                _vy = 0.08 if _tp[1] <= _midy else -0.08
                _pbox = _est_box(_tp[0] + _inset, _tp[1] + _vy, _ptxt,
                                 metrics=metrics)
                emit(name, "pinname", _ptxt, _pbox,
                     "west" if _inset > 0 else "east", size_scale=0.9)
        # v1.9.0 D1（任务书 §3）：国标门位号钉死在门上沿外侧居中，
        # 不进框内、不走候选面搜索（行距 2 格保证门上方净面）。
        # v1.11.0 M5：离门体上沿固定 0.35 格（旧值 0.02 骑在框上）；
        # 盒高取当前字号全高，位号/数值同侧同列。
        if drawing.get("layout_kind") in ("digital_gates", "digital_seq") \
                and str(btype or "").upper() in ("AND", "NAND", "OR", "NOR",
                                                 "XOR", "XNOR", "NOT", "BUFFER",
                                                 "DFF"):
            if drawing.get("layout_kind") == "digital_seq":
                # v1.15.0 A1 复核：位号放块下方 0.3 格，禁回路与符号之间。
                _dbox = _est_box(bc[0], rect[3] + 0.30, des_tex(name),
                                 metrics=metrics)
                emit(name, "des", des_tex(name), _dbox, "below",
                     size_scale=0.85)
            else:
                _h = metrics[2]
                dbox = [bc[0] - 0.20, rect[1] - 0.35 - _h,
                        bc[0] + 0.20, rect[1] - 0.35]
                emit(name, "des", des_tex(name), dbox, "north")
            continue
        # F-2（lead）：BLOCK 的块名由块内居中写出（两后端同源），再让标注层
        # 发一次 des 就是"名字印两遍"。Sum 不同：腔体内是 Σ，名字 S1 必须
        # 留在外面（继续走 des）。
        if str(btype or "").upper() == "BLOCK":
            continue
        # F-2（lead）：Sum / COUNTER 的位号进体——放在块内名称下方一行
        # （小字号 0.85×），不再漂在体外或落进端口/走线走廊。
        if str(btype or "").upper() in ("SUM", "COUNTER"):
            _bw = min(0.6, max(0.3, (rect[2] - rect[0]) * 0.45))
            _bh = 0.28
            _top = bc[1] + 0.32
            emit(name, "des", des_tex(name),
                 [bc[0] - _bw / 2.0, _top, bc[0] + _bw / 2.0, _top + _bh],
                 "south", size_scale=0.85)
            continue
        # own_block 与 glyph_obstacles 同值才能在障碍表里按值排除自身：
        # Q/M/J 用 `_glyph_rect`（与障碍表一致）；U 用 `_u_glyph_rect`。
        own_glyph = _glyph_rect(blk) if btype in ("Q", "M", "J") \
            else (_u_glyph_rect(blk) if btype == "U" else None)
        box, face = pick(name, bc, face_rect, des_tex(name), order,
                         own_block=own_glyph)
        rotate = 45.0 if faults.get(name) == "rot45" else 0.0
        emit(name, "des", des_tex(name), box, face, rotate=rotate,
             repick={"owner": name, "bc": bc, "rect": face_rect,
                     "text": des_tex(name), "order": order,
                     "own_block": own_glyph})

    # ---- 3. 端口名（spec 给了才印；自动名永远不印）----
    # v1.10.1 M5：端口名必须贴在自己那一列的外侧（教科书口径：Vin 在圆圈
    # 左边、Vout 在圆圈右边），而不是让通用面序去挑上下——旧实现把 A/B
    # 摆到端口上方/下方 1.5~2 格处，读图时对不上是哪个端口。
    _named_ports = [p for p in ports
                    if str(p.get("name") or "") and
                    str(p["name"])[0].isalpha()]
    _port_xs = [float(p["pos"][0]) for p in _named_ports]
    _px_lo = min(_port_xs) if _port_xs else 0.0
    _px_hi = max(_port_xs) if _port_xs else 0.0
    for port in ports:
        pname = str(port.get("name", "") or "")
        if not pname or not pname[0].isalpha():
            continue
        text = port_tex(pname)
        if text is None:
            continue
        x, row = port["pos"]
        if str(port.get("label_side") or "") == "south":
            _pbox = _est_box(float(x), float(row) + 0.35, text,
                             metrics=metrics)
            emit(pname, "port", text, _pbox, "below",
                 size_scale=port.get("label_scale"),
                 repick={"owner": pname, "bc": (x, row),
                         "rect": (x, row, x, row), "text": text,
                         "order": ("below",)})
            continue
        if _port_xs and abs(float(x) - _px_lo) < 1e-6 and len(_named_ports) > 1:
            _order = ("left",)
        elif _port_xs and abs(float(x) - _px_hi) < 1e-6:
            _order = ("right",)
        else:
            _order = _FACE_ORDER_BASE
        box, face = pick(pname, (x, row), (x, row, x, row), text, _order)
        emit(pname, "port", text, box, face,
             size_scale=port.get("label_scale"),
             repick={"owner": pname, "bc": (x, row),
                     "rect": (x, row, x, row), "text": text,
                     "order": _order})

    # v1.15.0 D-001：电源/地端口名作为一等标签（kind=portname）。
    # VCC 名在箭头上方、GND 名在三横下方；水平偏移避开端口竖引线。
    def _wire_len_in_box(box):
        n, tot = 16, 0.0
        for _item in drawing.get("wires") or []:
            if (isinstance(_item, (tuple, list)) and len(_item) >= 2
                    and isinstance(_item[0], (tuple, list))
                    and _item[0] and isinstance(_item[0][0], (tuple, list))):
                _pts = _item[0]
            else:
                _pts = _item
            for _a, _b in zip(_pts or [], (_pts or [])[1:]):
                _ln = ((_b[0] - _a[0]) ** 2 + (_b[1] - _a[1]) ** 2) ** 0.5
                _c = 0
                for _i in range(n + 1):
                    _t = _i / float(n)
                    _x = _a[0] + (_b[0] - _a[0]) * _t
                    _y = _a[1] + (_b[1] - _a[1]) * _t
                    if (box[0] <= _x <= box[2]
                            and box[1] <= _y <= box[3]):
                        _c += 1
                tot += _ln * _c / float(n + 1)
        return tot

    _glyphs = power_port_boxes(drawing)
    _pn_boxes = []
    _pp_all = list(drawing.get("power_ports") or [])
    _mid_x = (sum(float(p.get("pos", (0, 0))[0]) for p in _pp_all)
              / max(1, len(_pp_all)))
    for _pp in _pp_all:
        # v1.16 Step1b：真横轨只保留一个可视符号，其余端口不再发端口名标注。
        if _pp.get("vis") is False:
            continue
        _lab = str(_pp.get("label") or "").strip()
        _pos = _pp.get("pos")
        if not _lab or not _pos:
            continue
        _px, _py = float(_pos[0]), float(_pos[1])
        _is_vcc = str(_pp.get("kind") or "").lower() == "vcc"
        _ew = _est_box(_px, _py, _lab, metrics=metrics)
        _w = _ew[2] - _ew[0]
        _dx = _w / 2.0 + 0.05
        _in = 1.0 if _px <= _mid_x else -1.0
        if _is_vcc:
            _cands = []
            for _yy in (-0.78, -1.06, -1.34, -1.62, -2.00, -2.40):
                _cands.append((_px + _in * _dx, _py + _yy,
                               "right" if _in > 0 else "left"))
                _cands.append((_px - _in * _dx, _py + _yy,
                               "left" if _in > 0 else "right"))
        else:
            _cands = []
            for _yy in (0.72, 1.00, 1.30, 1.60, 2.00, 2.50):
                _cands.append((_px + _in * _dx, _py + _yy,
                               "right" if _in > 0 else "left"))
                _cands.append((_px - _in * _dx, _py + _yy,
                               "left" if _in > 0 else "right"))
            _cands.append((_px, _py + 0.78, "below"))
        _chosen = None
        _best = None
        for _cx, _cy, _face in _cands:
            _b = _est_box(_cx, _cy, _lab, metrics=metrics)
            _wl = _wire_len_in_box(_b)
            _bad = False
            for _r in _glyphs:
                _rr = _r["rect"]
                _ox = min(_b[2], _rr[2]) - max(_b[0], _rr[0])
                _oy = min(_b[3], _rr[3]) - max(_b[1], _rr[1])
                if _ox > 0 and _oy > 0:
                    _bad = True
                    break
            if not _bad:
                for _blk in drawing.get("blocks") or []:
                    _rr = _blk.get("rect")
                    if not _rr:
                        continue
                    _ox = min(_b[2], _rr[2]) - max(_b[0], _rr[0])
                    _oy = min(_b[3], _rr[3]) - max(_b[1], _rr[1])
                    if _ox > -0.05 and _oy > -0.05:
                        _bad = True
                        break
            if not _bad:
                for _ob in _pn_boxes:
                    _ox = min(_b[2], _ob[2]) - max(_b[0], _ob[0])
                    _oy = min(_b[3], _ob[3]) - max(_b[1], _ob[1])
                    if _ox > 0 and _oy > 0:
                        _bad = True
                        break
            if _bad:
                continue
            if _wl <= 0.05:
                _chosen = (_b, _face)
                break
            if _best is None or _wl < _best[0]:
                _best = (_wl, _b, _face)
        if _chosen is None and _best is not None:
            _chosen = (_best[1], _best[2])
        if _chosen is None:
            _chosen = (_est_box(_cands[0][0], _cands[0][1], _lab,
                                metrics=metrics), _cands[0][2])
        _pn_boxes.append(_chosen[0])
        emit("PWR:%s" % _pp.get("net"), "portname", _lab,
             _chosen[0], _chosen[1], size_scale=0.42)

    # v1.15.0 D-002：口袋隔断网的"同名网标"（src=D）作为一等标签
    # （kind=netname）进 labels[]——参与避让，并被 I8/I34 看见；不再压在
    # 值/位号/字形上。仅 D-002 生成的网标走这里（折行 L/R 网标保持原状，
    # 不牵动其它图）。锚点仍是导线端点（oracle 的 NET 引脚用 net_labels.pos）。
    _nl_boxes = []
    # v1.16：只有白名单网（clock/reset/bus）的拆袋网标才作为一等标签绘制；
    # 信号网（含 net3）禁止同名网标断线（与 V-CHK 同口径）。
    from schematic_grid import NETLABEL_SPLIT_NETS as _split_wl
    for _nl in drawing.get("net_labels") or []:
        if str(_nl.get("src")) != "D":
            continue
        if str(_nl.get("net")) not in _split_wl:
            continue
        _ap = _nl.get("pos")
        _txt = str(_nl.get("text") or "").strip()
        if not _ap or not _txt:
            continue
        _ax, _ay = float(_ap[0]), float(_ap[1])
        _eh = _est_box(_ax, _ay, _txt, metrics=metrics)
        _w = _eh[2] - _eh[0]
        _h = _eh[3] - _eh[1]
        _GAP = 0.30          # 与导线/标签的最小净空（格），抵实测盒偏大

        def _pad(_b, _d):
            return [_b[0] - _d, _b[1] - _d, _b[2] + _d, _b[3] + _d]

        _cands = []
        for _k in (1.0, 1.9, 2.8):
            _cands.append((_ax, _ay - (_h / 2 + _GAP) * _k))
            _cands.append((_ax, _ay + (_h / 2 + _GAP) * _k))
            _cands.append((_ax - (_w / 2 + _GAP) * _k, _ay))
            _cands.append((_ax + (_w / 2 + _GAP) * _k, _ay))
        for _sx in (-1.0, 1.0):
            for _sy in (-1.0, 1.0):
                _cands.append((_ax + _sx * (_w / 2 + _GAP),
                               _ay + _sy * (_h / 2 + _GAP)))
        _cands.append((_ax, _ay))

        def _hit(_b, _rr):
            return (min(_b[2], _rr[2]) - max(_b[0], _rr[0]) > 0.0
                    and min(_b[3], _rr[3]) - max(_b[1], _rr[1]) > 0.0)

        _chosen = None
        _best = None
        for _cx, _cy in _cands:
            _b = _est_box(_cx, _cy, _txt, metrics=metrics)
            # 导线净空：把盒外扩 GAP 仍不得碰到任何导线（实测盒略大）
            _wl = _wire_len_in_box(_pad(_b, _GAP))
            if _wl > 0.02:
                if _best is None or _wl < _best[0]:
                    _best = (_wl, _b)
                continue
            _bad = False
            for _dv in drawing.get("devices") or []:
                _rr = _dv.get("body_rect")
                if _rr and _hit(_pad(_b, 0.06), _rr):
                    _bad = True
                    break
            if not _bad:
                for _blk in drawing.get("blocks") or []:
                    _rr = _blk.get("rect")
                    if _rr and _hit(_pad(_b, 0.06), _rr):
                        _bad = True
                        break
            if not _bad:
                for _lb in labels:
                    _bb = _lb.get("box")
                    if _bb and _hit(_pad(_b, 0.04), _bb):
                        _bad = True
                        break
            if not _bad:
                for _nb in _nl_boxes:
                    if _hit(_pad(_b, 0.04), _nb):
                        _bad = True
                        break
            if _bad:
                continue
            _chosen = _b
            break
        if _chosen is None:
            _chosen = _best[1] if _best is not None else _eh
        _nl_boxes.append(_chosen)
        emit("NET:%s" % _nl.get("net"), "netname", _txt, _chosen, "center")

    # ---- 4. B21-4 标签盒相交的有界消解 ----
    # 贪心顺序放置下，后放的标签若所有候选面都不净，兜底按
    # (R26,R25,R12,...) 择少，可能选中与他人标签盒相交的面（G17 实测
    # '47kΩ'×'3.3kΩ'：B21-4 导线端点吸附引脚（wp）后，先前借用的导线
    # 缺口变压线面，兜底择少落到相交面）。只对确实相交的标签做有界重选：
    # 摘除自己的旧盒 → 排除当前面重选 → 新盒与任何其他标签盒都不相交
    # 才接受；否则回滚、换试对侧；双侧都无净面则保持现状（lint 如实报
    # 红）。没有盒相交的布局逐字节不变。
    def _try_repick_pair(idx):
        """v1.7.8 A4：成对标签的消解 = **整对重选**（拆对重选单个会把
        pair-split 重新引入）。des/val 相邻发射，按 owner+pair 定位伙伴；
        当前面已撞，排除后整对重选；新双盒与其余任何标签盒都不相交且
        gate_free 才接受，否则回滚保持现状（lint 如实报红）。"""
        info = repick_info[idx]
        lb = labels[idx]
        partner = None
        for j in (idx - 1, idx + 1):
            if 0 <= j < len(labels) and labels[j]["owner"] == lb["owner"] \
                    and repick_info[j] and repick_info[j].get("pair"):
                partner = j
                break
        if partner is None:
            return False
        lb2 = labels[partner]
        # des/val 角色按 kind 定（labels 条目带 kind）
        if lb["kind"] == "des":
            des_lb, val_lb = lb, lb2
            des_i, val_i = idx, partner
        else:
            des_lb, val_lb = lb2, lb
            des_i, val_i = partner, idx
        des_info, val_info = repick_info[des_i], repick_info[val_i]
        old_boxes = [tuple(des_lb["box"]), tuple(val_lb["box"])]
        # 从 ctx.placed 摘除两盒（按值匹配）
        for ob, t, own in ((old_boxes[0], des_lb["text"], des_lb["owner"]),
                           (old_boxes[1], val_lb["text"], val_lb["owner"])):
            hit = None
            for k, (b, t2, d) in enumerate(ctx.placed):
                if d == own and t2 == t and len(b) == 4 and \
                        all(abs(float(b[m]) - ob[m]) < 1e-9 for m in range(4)):
                    hit = k
                    break
            if hit is None:
                ctx.placed.extend([(list(old_boxes[0]), des_lb["text"],
                                    des_lb["owner"]),
                                   (list(old_boxes[1]), val_lb["text"],
                                    val_lb["owner"])])
                return False
            ctx.placed.pop(hit)
        dbox, vbox, face = _pick_pair(
            des_info["owner"], des_info["bc"], des_info["rect"],
            des_info["text"], val_info["text"], des_info["order"],
            own_block=des_info.get("own_block"),
            exclude_faces=(des_lb["anchor"],),
            soft_r27=des_info.get("soft_r27", False))
        new_boxes = (tuple(dbox), tuple(vbox))
        if any(_boxes_overlap(nb, tuple(o["box"]))
               for nb in new_boxes
               for k, o in enumerate(labels)
               if k not in (des_i, val_i)):
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG repick-pair %s: %s clash, rollback\n"
                                 % (des_lb["owner"], face))
            for ob, t, own in ((old_boxes[0], des_lb["text"], des_lb["owner"]),
                               (old_boxes[1], val_lb["text"],
                                val_lb["owner"])):
                ctx.place(list(ob), t, own)     # 回滚
            return False
        if not (gate_free(dbox, des_info["owner"], des_info.get("own_block"))
                and gate_free(vbox, des_info["owner"],
                              des_info.get("own_block"))):
            if os.environ.get("SCH_LABELS_DEBUG"):
                sys.stderr.write("DBG repick-pair %s: not gate-free (%s), rollback\n"
                                 % (des_lb["owner"], face))
            for ob, t, own in ((old_boxes[0], des_lb["text"], des_lb["owner"]),
                               (old_boxes[1], val_lb["text"],
                                val_lb["owner"])):
                ctx.place(list(ob), t, own)     # 回滚
            return False
        if os.environ.get("SCH_LABELS_DEBUG"):
            sys.stderr.write("DBG repick-pair %s: %s -> %s OK\n"
                             % (des_lb["owner"], des_lb["anchor"], face))
        for lbi, nbi in ((des_lb, dbox), (val_lb, vbox)):
            lbi["box"] = list(nbi)
            lbi["anchor"] = face
            lbi["pos"] = ((nbi[0] + nbi[2]) / 2.0, (nbi[1] + nbi[3]) / 2.0)
            ctx.place(list(nbi), lbi["text"], lbi["owner"])
        return True

    def _try_repick(idx):
        info = repick_info[idx]
        if not info:
            return False
        if info.get("pair"):
            return _try_repick_pair(idx)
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
                         own_block=info.get("own_block"),
                         soft_r27=info.get("soft_r27", False))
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

    # v1.18：标签合法化器（label legalizer）——面枚举都失败时的最后一道
    # 几何兜底：把重叠的**整个 owner 标签组**（位号+值）一起平移，候选
    # 只接受"不与任何其它标签/本体/导线/页框相交"的位置。它不知道语义，
    # 只负责让"两个已画出来的标签"不再叠字（G14 的 G1/RC 即此）。
    def _owner_indices(own):
        return [i for i, lb in enumerate(labels) if lb["owner"] == own]

    def _shift_owner(own, dx, dy):
        idxs = _owner_indices(own)
        new_boxes = []
        # gate_free 会读 ctx.placed；先把本 owner 的旧盒摘掉，否则新盒与
        # 自己的旧盒 100% 相交，任何平移都会被误判为"压标签"。
        saved_ctx = list(ctx.placed)
        ctx.placed = [(b, t, d) for (b, t, d) in ctx.placed
                      if str(d) != str(own)]
        try:
            for i in idxs:
                b = labels[i]["box"]
                nb = [b[0] + dx, b[1] + dy, b[2] + dx, b[3] + dy]
                if frame is not None and (nb[0] < frame[0] or nb[1] < frame[1]
                                          or nb[2] > frame[2] or nb[3] > frame[3]):
                    if os.environ.get("SCH_LABELS_DEBUG"):
                        sys.stderr.write("DBG shift %s frame fail %r\n"
                                         % (own, nb))
                    return False
                for j, other in enumerate(labels):
                    if j in idxs:
                        continue
                    if _boxes_overlap(nb, other["box"]):
                        if os.environ.get("SCH_LABELS_DEBUG"):
                            sys.stderr.write("DBG shift %s overlap %s %r\n"
                                             % (own, other["owner"], nb))
                        return False
                info = repick_info[i]
                if info and not hard_free(nb, info["owner"],
                                          info.get("own_block")):
                    if os.environ.get("SCH_LABELS_DEBUG"):
                        sys.stderr.write("DBG shift %s hard_free fail %r\n"
                                         % (own, nb))
                    return False
                new_boxes.append((i, nb))
        finally:
            ctx.placed = saved_ctx
        for i, nb in new_boxes:
            labels[i]["box"] = nb
            labels[i]["pos"] = ((nb[0] + nb[2]) / 2.0,
                                (nb[1] + nb[3]) / 2.0)
            # 同步 ctx.placed 中旧盒 → 新盒，后续 shift 的避让才准
            for k, (b, t, d) in enumerate(ctx.placed):
                if str(d) == str(own) and t == labels[i].get("text"):
                    ctx.placed[k] = (nb, t, d)
                    break
        return True

    def _relocate_owner_face(own, face):
        """把 owner 的整组标签换到另一个候选面（比纯平移更彻底）。"""
        idxs = _owner_indices(own)
        des_i = next((i for i in idxs if labels[i]["kind"] == "des"), None)
        val_i = next((i for i in idxs if labels[i]["kind"] == "val"), None)
        if des_i is None:
            return False
        info = repick_info[des_i]
        d_cands = _face_boxes(info["bc"], info["rect"], labels[des_i]["text"],
                              metrics=metrics, gap=gap)
        if face not in d_cands:
            return False
        dbox = d_cands[face]
        vbox = None
        if val_i is not None:
            v_cands = _face_boxes(info["bc"], info["rect"],
                                  labels[val_i]["text"], wide=True,
                                  metrics=metrics, gap=gap)
            vbox = v_cands[face]
            hv = vbox[3] - vbox[1]
            if face in ("above", "above-right", "above-left"):
                vbox = [vbox[0], dbox[1] - _PAIR_GAP - hv, vbox[2],
                        dbox[1] - _PAIR_GAP]
            else:
                vbox = [vbox[0], dbox[3] + _PAIR_GAP, vbox[2],
                        dbox[3] + _PAIR_GAP + hv]
    # 其余面同检查
        boxes = [dbox] + ([vbox] if vbox is not None else [])
        saved_ctx = list(ctx.placed)
        ctx.placed = [(b, t, d) for (b, t, d) in ctx.placed
                      if str(d) != str(own)]
        try:
            for bx in boxes:
                if frame is not None and (bx[0] < frame[0] or bx[1] < frame[1]
                                          or bx[2] > frame[2] or bx[3] > frame[3]):
                    return False
                for j, other in enumerate(labels):
                    if j in idxs:
                        continue
                    if _boxes_overlap(bx, other["box"]):
                        return False
                if not hard_free(bx, info["owner"], info.get("own_block")):
                    if os.environ.get("SCH_LABELS_DEBUG"):
                        sys.stderr.write("DBG face %s:%s hard_free fail %r\n"
                                         % (own, face, bx))
                    return False
        finally:
            ctx.placed = saved_ctx
        labels[des_i]["box"] = dbox
        labels[des_i]["pos"] = ((dbox[0] + dbox[2]) / 2.0,
                                (dbox[1] + dbox[3]) / 2.0)
        labels[des_i]["anchor"] = face
        if val_i is not None:
            labels[val_i]["box"] = vbox
            labels[val_i]["pos"] = ((vbox[0] + vbox[2]) / 2.0,
                                    (vbox[1] + vbox[3]) / 2.0)
            labels[val_i]["anchor"] = face
        return True

    def _legalize_labels():
        # 步长按字高 + 0.12 格；最多 40 次，避免死循环
        _steps = []
        for mag in (0.45, 0.75, 1.10, 1.50, 2.00):
            for dx, dy in ((-mag, 0), (mag, 0), (0, -mag), (0, mag),
                           (-mag, -mag), (mag, -mag), (-mag, mag), (mag, mag)):
                _steps.append((dx, dy))
        for _ in range(40):
            worst = None
            for i in range(len(labels)):
                for j in range(i + 1, len(labels)):
                    a = labels[i]["box"]
                    b = labels[j]["box"]
                    w = min(a[2], b[2]) - max(a[0], b[0])
                    h = min(a[3], b[3]) - max(a[1], b[1])
                    if w > 0 and h > 0:
                        area = w * h
                        frac = area / max(1e-9, min(
                            (a[2] - a[0]) * (a[3] - a[1]),
                            (b[2] - b[0]) * (b[3] - b[1])))
                        if worst is None or frac > worst[0]:
                            worst = (frac, i, j)
            if worst is None:
                return
            _f, i, j = worst
            # 先试着整体移动"后放置"的一方；不行再试另一方
            moved = False
            for own in (labels[j]["owner"], labels[i]["owner"]):
                cur_face = labels[_owner_indices(own)[0]]["anchor"]
                for face in _FACE_ORDER_BASE:
                    if face == cur_face:
                        continue
                    if _relocate_owner_face(own, face):
                        moved = True
                        break
                if moved:
                    break
                for dx, dy in _steps:
                    if _shift_owner(own, dx, dy):
                        moved = True
                        break
                if moved:
                    break
            if not moved:
                return

    # 只对出版通道（circuitikz / engine=v2）做合法化；mpl legacy 的标签
    # 基线逐字节冻结（P1 符号集成门依赖它的历史位置）。
    if str((spec or {}).get("backend") or "").strip().lower() != "mpl" \
            and str((spec or {}).get("engine") or "").strip().lower() == "v2":
        _legalize_labels()

    # v1.8.4 A：统一成对标签顺序为「位号在上、值在下」（全图、全面一致）。
    # 只对 above/above-right/above-left 生效——这些面原本 val 在外侧（上），
    # 同图会与 below/left/right 的「位号在上」混排。在最终计划层把 val 换到
    # 贴本体侧、des 换到外侧：两盒并集与交换前**完全相同**
    # （外沿 = base-hv-g-hd，内沿 = base），故不引入新的压线/越框，
    # 也不改 _pair_box 的候选几何与任何阈值。
    _ABOVE_FACES = ("above", "above-right", "above-left")
    _gap_map = spec.get("pair_gap") or {}
    _pairs = {}
    # G12 已签字冻结（四顶点 + 7 个位号一个都不许动）：整图跳过顺序重排。
    # 它的 above-right 配对（C）是斜向堆叠、且不参与 pair_order（非竖直），
    # 重排只会白白挪动签字位号。
    for _lb in ([] if spec.get("pair_order_freeze") else labels):
        _pairs.setdefault((_lb["owner"], _lb["anchor"]), {})[_lb["kind"]] = _lb
    for (_own, _face), _pk in _pairs.items():
        if "des" not in _pk or "val" not in _pk:
            continue
        _d, _v = _pk["des"], _pk["val"]
        _db, _vb = _d["box"], _v["box"]
        _hd, _hv = _db[3] - _db[1], _vb[3] - _vb[1]
        _base = _db[3]
        _g = _gap_map.get(_own, _PAIR_GAP_SRC if _own in _src_names
                          else _PAIR_GAP)
        _dx = abs((_db[0] + _db[2]) / 2.0 - (_vb[0] + _vb[2]) / 2.0)
        # v1.8.5 lead：above* 的"近竖直"判定由 0.15 放宽到 0.30 格。
        # 原因：计划盒与渲染盒的 x 中心有系统性偏差（值/位号的实测文本宽度
        # ≠ 估计宽度，中心外移 2–5pt）。RC、RC_3 这类在计划里 dx≈0.17–0.18
        # 被当成"斜向"跳过，渲染出来却是正上方（PDF 实测 dx≈4–7pt）。
        # 判据吃计划坐标 → 双双漏，看图才发现。
        # 0.30 只覆盖"肉眼即竖直"的档位，真正斜向的（G4/G11）仍在 0.30 之外
        # 不动。v1.8.8 起交换改按角色重锚（见下），不再是纯中心互换。
        if _face in _ABOVE_FACES and _dx < 0.30:
            # v1.8.8 S1：按角色重锚，不用纯中心互换。
            # 交换目标：位号在外侧（上）、数值在内侧（贴本体）——与 below/left/right
            # 的「位号在上、值在下」一致。旧实现保持两盒中心互换，位号（两行）与
            # 数值（一行）高度不等时外侧盒被推出，并集发散（G4/G11 detach、
            # G12 porder）。
            # 这里以 des 的内侧边 _base 为锚：val 占 [base-hv, base]，des 紧随其
            # 上方 [base-hv-g-hd, base-hv-g]。并集上下界 = [base-(hd+g+hv), base]，
            # 与交换前完全相同（不随顺序变），故不引入新的压线/越框。
            _new_val = [_vb[0], _base - _hv, _vb[2], _base]
            _new_des = [_db[0], _base - _hv - _g - _hd,
                        _db[2], _base - _hv - _g]
            _old_u = [min(_db[0], _vb[0]), min(_db[1], _vb[1]),
                      max(_db[2], _vb[2]), max(_db[3], _vb[3])]
            _new_u = [min(_new_des[0], _new_val[0]),
                      min(_new_des[1], _new_val[1]),
                      max(_new_des[2], _new_val[2]),
                      max(_new_des[3], _new_val[3])]
            # 并集若向外发散超过 0.05 格则放弃交换（保持原盒），不发散才采用。
            if (_new_u[0] < _old_u[0] - 0.05 or _new_u[1] < _old_u[1] - 0.05
                    or _new_u[2] > _old_u[2] + 0.05
                    or _new_u[3] > _old_u[3] + 0.05):
                continue
            _nd, _nb = _new_des, _new_val
        elif _own in _gap_map:
            # 该 owner 显式要求加大对内间距（其余面维持 pos 不变，只挪 val）。
            _nd = _db
            _nb = [_vb[0], _db[3] + _g, _vb[2], _db[3] + _g + _hv]
        else:
            continue
        _d["box"], _v["box"] = _nd, _nb
        _d["pos"] = ((_nd[0] + _nd[2]) / 2.0, (_nd[1] + _nd[3]) / 2.0)
        _v["pos"] = ((_nb[0] + _nb[2]) / 2.0, (_nb[1] + _nb[3]) / 2.0)

    # v1.14.1 S9：标注不得被**符号墨迹/导线**贯穿（I34 的本体侧镜像）。
    # 只对已经相交的标签做最小让位，不参与全局重排（避免无关图被挤红）。
    _pp_rects = [p["rect"] for p in power_port_boxes(drawing)]
    _dev_boxes = [(_rect_xy(dv["body_rect"]), str(dv.get("name")))
                  for dv in devices]
    _dev_pad = 0.12
    if os.environ.get("DSH_DEBUG_LABEL"):
        print("NUDGE start pp=%d dev=%d labels=%d"
              % (len(_pp_rects), len(_dev_boxes), len(labels)),
              file=sys.stderr)
        for _lb0 in labels:
            if str(_lb0.get("owner")) in ("Vin", "Vout"):
                print("  LAB %s %s box=%s" % (_lb0.get("owner"),
                                              _lb0.get("kind"),
                                              [round(_v, 2) for _v in _lb0["box"]]),
                      file=sys.stderr)
        for _r in _pp_rects:
            print("  PP %s" % [round(_v, 2) for _v in _r], file=sys.stderr)

    def _dev_hit(box, owner):
        for _r, _nm in _dev_boxes:
            if _nm == owner:
                continue
            if _boxes_overlap([_r[0] - _dev_pad, _r[1] - _dev_pad,
                               _r[2] + _dev_pad, _r[3] + _dev_pad], box):
                return True
        return False

    def _wire_hit(box):
        for _pts, _n, _ow in drawing.get("wires") or []:
            for _a, _b in zip(_pts, _pts[1:]):
                if _seg_rect_hit(_a, _b, box[0], box[1], box[2], box[3]):
                    return True
        return False

    _by_owner = {}
    for _i0, _lb0 in enumerate(labels):
        _by_owner.setdefault(str(_lb0.get("owner") or ""), []).append(_i0)
    _units, _seen_owner = [], set()
    for _i0, _lb0 in enumerate(labels):
        _o0 = str(_lb0.get("owner") or "")
        if _o0 in _seen_owner:
            continue
        _idxs = _by_owner.get(_o0) or [_i0]
        _kk = {str(labels[_j].get("kind") or "") for _j in _idxs}
        _units.append(_idxs if {"des", "val"} <= _kk else [_i0])
        _seen_owner.add(_o0)
    if (os.environ.get("SCHEMATIC_MUT_LABEL_INK") != "keep"
            and not (spec or {}).get("_template_info")
            and (_pp_rects or _dev_boxes)):
        _offs = []
        for _rr in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0,
                    4.5, 5.0, 5.5, 6.0):
            for _ux, _uy in ((0, -1), (0, 1), (-1, 0), (1, 0),
                             (-1, -1), (1, -1), (-1, 1), (1, 1)):
                _offs.append((round(_ux * _rr, 2), round(_uy * _rr, 2)))

        def _bad_box(_bx, _own):
            return (any(_boxes_overlap(_bx, _r) for _r in _pp_rects)
                    or _dev_hit(_bx, _own) or _wire_hit(_bx))

        def _clear_box(_bx, _own, _skip):
            if (_bx[0] < frame[0] or _bx[1] < frame[1]
                    or _bx[2] > frame[2] or _bx[3] > frame[3]):
                return False
            if any(_boxes_overlap(_bx, _r) for _r in _pp_rects):
                return False
            if _dev_hit(_bx, _own):
                return False
            if any(_boxes_overlap(_bx, _g) for _g in glyph_obstacles):
                return False
            if any(_boxes_overlap(_bx, _r) for _r in block_rects):
                return False
            if any(_boxes_overlap(_bx, labels[_j]["box"])
                   for _j in range(len(labels)) if _j not in _skip):
                return False
            return not _wire_hit(_bx)

        for _idxs in _units:
            # des/val 成对时只处理**压到电源/地端口**的那一只：单独微移可
            # 保持 pair 相对位置（S9 已验证）；压本体/导线交给初始 pick。
            if len(_idxs) > 1:
                _pp_bad = [j for j in _idxs
                           if any(_boxes_overlap(labels[j]["box"], _r)
                                  for _r in _pp_rects)]
                if not _pp_bad:
                    continue
                _idxs = _pp_bad[:1]
            _own = str(labels[_idxs[0]].get("owner") or "")
            if not any(_bad_box(labels[_j]["box"], _own) for _j in _idxs):
                continue
            if os.environ.get("DSH_DEBUG_LABEL"):
                print("NUDGE bad %s" % _own, file=sys.stderr)
            _skip = set(_idxs)
            _max_r = 1.2 if str(labels[_idxs[0]].get("kind")) == "port" else 6.0
            _moved = False
            for _dx, _dy in _offs:
                if (_dx * _dx + _dy * _dy) ** 0.5 > _max_r + 1e-9:
                    continue
                _nbs = []
                for _j in _idxs:
                    _b0 = labels[_j]["box"]
                    _nbs.append([_b0[0] + _dx, _b0[1] + _dy,
                                 _b0[2] + _dx, _b0[3] + _dy])
                if all(_clear_box(_nb, _own, _skip) for _nb in _nbs):
                    for _j, _nb in zip(_idxs, _nbs):
                        labels[_j]["box"] = _nb
                        labels[_j]["pos"] = ((_nb[0] + _nb[2]) / 2.0,
                                             (_nb[1] + _nb[3]) / 2.0)
                    _moved = True
                    break
            if (not _moved) and os.environ.get("DSH_DEBUG_LABEL"):
                print("NUDGE fail %s" % _own, file=sys.stderr)

    if _DEBUG_PICK:
        for _lb in labels:
            print("    FINAL %-6s %-10s face=%-12s flags=%s"
                  % (_lb["owner"], _lb["vis"], _lb["anchor"],
                     lint_state(_lb["box"], _lb["owner"])[:4]))
    # v1.14.0 S6 变异钩子（仅测试注入，默认关闭）：
    #   MUT-L7：把指定位号的墨迹框中心塞进它自己的符号本体（I7 必红）；
    #   MUT-L8：把第二个标签挪到第一个标签中心（I8 必红）。
    if _MUT_L7_OWNER:
        _owner_rects = {}
        for _d in drawing.get("devices") or []:
            _owner_rects[str(_d.get("name"))] = _rect_xy(_d["body_rect"])
        for _b in drawing.get("blocks") or []:
            _owner_rects[str(_b.get("name"))] = _glyph_rect(_b)
        _oc = _owner_rects.get(str(_MUT_L7_OWNER))
        if _oc:
            _cc = ((_oc[0] + _oc[2]) / 2.0, (_oc[1] + _oc[3]) / 2.0)
            for _lb in labels:
                if str(_lb.get("owner")) == str(_MUT_L7_OWNER):
                    _w = _lb["box"][2] - _lb["box"][0]
                    _h = _lb["box"][3] - _lb["box"][1]
                    _lb["pos"] = _cc
                    _lb["box"] = [_cc[0] - _w / 2.0, _cc[1] - _h / 2.0,
                                  _cc[0] + _w / 2.0, _cc[1] + _h / 2.0]
    if _MUT_L8_PAIR:
        _a, _b = _MUT_L8_PAIR
        _la = next((x for x in labels if str(x.get("owner")) == str(_a)), None)
        if _la is not None:
            for _lb in labels:
                if str(_lb.get("owner")) == str(_b):
                    _lb["pos"] = tuple(_la["pos"])
                    _w = _lb["box"][2] - _lb["box"][0]
                    _h = _lb["box"][3] - _lb["box"][1]
                    _lb["box"] = [_la["pos"][0] - _w / 2.0,
                                  _la["pos"][1] - _h / 2.0,
                                  _la["pos"][0] + _w / 2.0,
                                  _la["pos"][1] + _h / 2.0]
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


def _is_designator(name):
    """位号（R1/C2/Q1/U1/J1/RL/Rf…）vs 电量/网络标签（VCC/VEE/Vbe/Vin…）。

    des-anchor 只约束**位号**：电源/测量标签的锚点按惯例可以贴被测量元件
    或电源轨，不按"必须贴符号本体"判。
    """
    return not re.match(r"^[VI][A-Za-z]+$", str(name or ""))


def _q_body_rect(blk):
    """三端器件**画出本体**（圆/条）估计盒：C/E(D/S) 轴中点 ±0.56。

    _glyph_rect 含 B→C/E 的基极引线，是"障碍/压线"口径；位号锚点必须用
    圆/条本身（G3 的 Q1 用 _glyph_rect 时 left 面落到基极引线末端，
    实测 2.09 格；换成本体后为 0.28 格级）。
    """
    tset = blk.get("terminals", {})
    pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
    if not pair:
        return _glyph_rect(blk)
    mx = sum(p[0] for p in pair) / len(pair)
    my = sum(p[1] for p in pair) / len(pair)
    return (mx - 0.56, my - 0.56, mx + 0.56, my + 0.56)


def _u_glyph_rect(blk):
    """运放三角形墨迹估计盒（引擎坐标）：分配框中心 ±(0.85, 0.70)。

    3×4 分配区（B..out 引脚跨距）不是画出来的符号，不能当位号锚点；
    三角实际约 1.7×1.4 格，旧 ±(0.45,0.55) 估计偏小会让邻居标签压进
    三角（G19 R3b 13%）。
    """
    bc = _rect_center(blk["rect"])
    return (bc[0] - 0.85, bc[1] - 0.70, bc[0] + 0.85, bc[1] + 0.70)


def _glyph_rect(blk):
    """三端块的字形墨迹估计盒（引擎坐标）。

    v1.7.8：旧口径 = C/E（D/S）中点 ±0.55——符号画在**基极到 C/E 轴
    之间**，中点 ±0.55 对 B/G 在侧面的取向整体偏到轴一侧（G18 的 QP：
    C/E 轴 x=4、B=(2,4)，门侧实测墨迹引擎坐标 [2.10,3.44,4.00,4.56]，
    旧盒 [3.45,3.45,4.55,4.55] 完全错位——C1 des 压进真墨迹 9% 而构造
    侧全盲）。新口径：墨迹核 = bbox(B, C/E 中点)，沿 B→轴方向外扩
    0.15（圆/三角端头探出），垂直方向外扩 0.56（实测圆半径）；
    B 缺失或 C/E 斜置（菱形桥臂 45°，轴向走廊同款跳过理由）回退旧
    ±0.55 口径。与 mpl 旧布置代码的 glyph_rows 提示一致；块包络
    （B..C/E 跨距）含大量引线空白，不能当字形外沿用。
    """
    tset = blk.get("terminals", {})
    pair = [tset.get(k) for k in ("C", "E", "D", "S") if tset.get(k)]
    ctrl = None
    for key in ("B", "G", "in1"):
        if tset.get(key):
            ctrl = tset[key]
            break
    if pair and ctrl is not None:
        mx = sum(p[0] for p in pair) / len(pair)
        my = sum(p[1] for p in pair) / len(pair)
        cx, cy = float(ctrl[0]), float(ctrl[1])
        if abs(pair[0][0] - pair[-1][0]) <= EPS:      # C/E 轴竖直
            x0, x1 = min(cx, mx) - 0.15, max(cx, mx) + 0.15
            y0, y1 = my - 0.56, my + 0.56
            return (x0, y0, x1, y1)
        if abs(pair[0][1] - pair[-1][1]) <= EPS:      # C/E 轴水平
            y0, y1 = min(cy, my) - 0.15, max(cy, my) + 0.15
            x0, x1 = mx - 0.56, mx + 0.56
            return (x0, y0, x1, y1)
    bc = _rect_center(blk["rect"])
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
    # v1.10.1 M5：有具名端口时两端各留出端口名的位置（否则"外侧"面恒被判
    # 出框，端口名只能退到上下，读图时对不上端口）。
    pad_l = pad_r = FRAME_PAD
    _named = [p for p in drawing.get("ports", [])
              if str(p.get("name") or "") and str(p["name"])[0].isalpha()]
    if _named:
        _pnx = [float(p["pos"][0]) for p in _named]
        if abs(min(xs) - min(_pnx)) < 1e-6:
            pad_l = FRAME_PAD + 1.4
        if abs(max(xs) - max(_pnx)) < 1e-6:
            pad_r = FRAME_PAD + 1.4
    return (min(xs) - pad_l, min(ys) - FRAME_PAD,
            max(xs) + pad_r, max(ys) + FRAME_PAD)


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
