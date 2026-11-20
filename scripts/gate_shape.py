#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""门形判据（v1.10.0 T8）：从**最终 SVG 墨迹**反推门族，不做 tex 字符串比对。

背景：ANSI 异形门体内没有运算符字形（`&`/`≥1`/`=1` 是 IEC 矩形门的特征），
E1 的"字形反推"在异形下失效。本模块把"这门画成了 and 还是 or"变成几何
判定，供两处共用（单一实现，避免判据分叉）：
  * `digital_electrical.run_e1_e5` 的 E1（图门型 = spec 门型）；
  * `digital_gate_cases` 的 gate-* 判据与 MUT-G1..G6 变异。

几何口径（与 scripts/gate_skins.py 同一张表）：
  * and  ：左边一条贯穿体高的竖直线 + 右边圆弧（无长直右边界）
  * or   ：左边是曲线（无贯穿竖直线）
  * xor  ：or 轮廓前方 3u 处多一条平行弧（中线处出现两个 x 簇）
  * not  ：三角形（存在两条长斜边，右顶点在中线）
  * 反相泡：输出端 r=3u 的圆（NAND/NOR/XNOR/NOT 必须有，其余不许有）
"""

import math

import gate_skins

TOL_EDGE = 0.01          # 格（引脚贴边容差，任务书 §3.6）
TOL_X = 0.012            # 格（"同一竖线/同一 x 簇"容差）


def _grid_segments(fig, rect, k):
    """门体附近的墨迹段（格坐标，原点 = 门体左上角，y 向下）。

    只取**两端都落在门体 bbox（外扩 0.02 格）内**的段：导线从引脚向外
    延伸，外端点会越界，自动被排除；门体轮廓线正好贴在 bbox 上。
    """
    x0, y0, x1, y1 = rect
    # 侧写 block_borders 与墨迹之间有 ≤0.04 格的标定残差（页边 2pt 量级），
    # 夹取窗口必须盖住，否则轮廓的直边会被裁掉、只剩圆弧。
    pad = 0.06 * k
    out = []
    for seg in fig["svg_data"].get("segments") or []:
        (ax, ay), (bx, by) = seg["p1"], seg["p2"]
        if not all(x0 - pad <= x <= x1 + pad for x in (ax, bx)):
            continue
        if not all(y0 - pad <= y <= y1 + pad for y in (ay, by)):
            continue
        out.append(((ax - x0) / k, (ay - y0) / k,
                    (bx - x0) / k, (by - y0) / k))
    return out


def _long_vertical(segs, x_target, h, tol_x=0.03, min_frac=0.7):
    for ax, ay, bx, by in segs:
        if abs(ax - bx) <= TOL_X and abs(ax - x_target) <= tol_x:
            lo, hi = sorted((ay, by))
            if hi - lo >= min_frac * h:
                return True
    return False


def _long_horizontal(segs, y_target, w, tol_y=0.03, min_frac=0.7):
    for ax, ay, bx, by in segs:
        if abs(ay - by) <= TOL_X and abs(ay - y_target) <= tol_y:
            lo, hi = sorted((ax, bx))
            if hi - lo >= min_frac * w:
                return True
    return False


def _is_rectangle(segs, w, h):
    return (_long_vertical(segs, 0.0, h)
            and _long_vertical(segs, w, h)
            and _long_horizontal(segs, 0.0, w)
            and _long_horizontal(segs, h, w))


def _has_diagonal(segs, min_dx=0.15, min_dy=0.15):
    for ax, ay, bx, by in segs:
        if abs(ax - bx) >= min_dx and abs(ay - by) >= min_dy:
            return True
    return False


def _mid_clusters(segs, y_mid, x_lo, x_hi, tol=2.0 * gate_skins.U):
    """中线处墨迹的 x 簇（数量 ≥2 → 有并行前弧）。"""
    xs = []
    for ax, ay, bx, by in segs:
        if abs(ay - by) <= TOL_X:
            if abs(ay - y_mid) <= 0.04:
                xs.append((ax + bx) / 2.0)
            continue
        lo, hi = sorted((ay, by))
        if lo - 0.01 <= y_mid <= hi + 0.01:
            t = (y_mid - ay) / (by - ay)
            xs.append(ax + (bx - ax) * t)
    xs = sorted(x for x in xs if x_lo - 0.02 <= x <= x_hi + 0.02)
    n = 1 if xs else 0
    for a, b in zip(xs, xs[1:]):
        if b - a > tol:
            n += 1
    return n


def read_operator(fig, rect, k, margin=0.0):
    """体内运算符（IEC 口径）：只吃由 &/=≥/1 组成的字形，按 x 拼接后归一。

    TikZ 会把 `≥1`/`=1` 拆成多个 <use>；位号/外框文字也可能被拆出单个 "1"
    （MUT-D1 的 "A1F"）。所以先过滤字符集、再按优先级归一，而不是直接相信
    拼接结果。
    """
    scale = k / 28.34645669
    mx = margin * (rect[2] - rect[0])
    my = margin * (rect[3] - rect[1])
    glyphs = [g for g in fig["glyphs"]
              if rect[0] + mx <= g["pos"][0] <= rect[2] - mx
              and rect[1] + my <= g["pos"][1] <= rect[3] - my
              and g["size"] >= 8.0 * scale
              and str(g.get("text") or "").strip()
              and set(str(g["text"]).strip()) <= set("&=≥1")]
    glyphs.sort(key=lambda g: g["pos"][0])
    s = "".join(str(g["text"]).strip().replace(" ", "") for g in glyphs)
    if "&" in s:
        return "&"
    if "=" in s:
        return "=1" if "1" in s else ""
    if "≥" in s:
        return "≥1" if "1" in s else ""
    return "1" if "1" in s else ""


def classify(fig, name, style, k, has_bubble=False, body=None):
    """返回 (family, detail)；family ∈ and/or/xor/not/buffer/None。

    style="iec" 时改用体内运算符反推（矩形门语义），调用方传 bubble。
    """
    style = gate_skins.normalize_skin(style)
    if style == "iec":
        rect = fig["gates"][name]
        op = read_operator(fig, rect, k)
        table = {"&": "and", "≥1": "or", "=1": "xor"}
        if op in table:
            return table[op], "体内运算符 %r" % op
        if op == "1":
            return ("not" if has_bubble else "buffer"), "体内 1 + 泡=%s" % has_bubble
        return None, "体内无可用运算符（%r）" % op

    rect = fig["gates"][name]
    # 门体尺寸取**皮肤表**（槽位 rect 比异形宽：AND 0.84 vs 槽 1.0），
    # 用槽宽找右边竖线会永远找不到（实测 MUT-G1 假绿）
    w, h = body if body else ((rect[2] - rect[0]) / k,
                              (rect[3] - rect[1]) / k)
    segs = _grid_segments(fig, rect, k)
    if not segs:
        return None, "门体附近无墨迹"
    if _is_rectangle(segs, w, h):
        return "rect", "四边全直（矩形，不是异形）"
    left_v = _long_vertical(segs, 0.0, h)
    if _has_diagonal(segs):
        return ("not" if has_bubble else "buffer"), "三角轮廓（斜边）"
    if left_v:
        return "and", "左边贯穿竖直线"
    n = _mid_clusters(segs, h / 2.0, 0.0, 8.0 * gate_skins.U)
    if n >= 2:
        return "xor", "中线处 %d 条并行弧" % n
    return "or", "左边为曲线（无贯穿竖直线）"


def bubble_centers(fig, k):
    """门体附近的小圆（反相泡候选）：[(cx 格, cy 格, r 格)]，绝对坐标。"""
    out = []
    for c in fig["svg_data"].get("circles") or []:
        r = c["r"] / k
        if 0.04 <= r <= 0.12:
            out.append((c["c"][0], c["c"][1], r))
    return out


def output_bubble(fig, name, k):
    """门 name 输出端附近是否有泡；返回 (bool, 圆或 None)。"""
    rect = fig["gates"][name]
    cy = (rect[1] + rect[3]) / 2.0
    for c in bubble_centers(fig, k):
        dx = (c[0] - rect[2]) / k
        dy = (c[1] - cy) / k
        if -0.10 <= dx <= 0.20 and abs(dy) <= 0.06:
            return True, c
    return False, None


def input_bubble(fig, name, k, pins):
    """输入脚附近的泡（active_low 语义用）：True 表示至少一个输入脚有泡。"""
    for pname, pt in (pins or {}).items():
        if not pname.startswith("in"):
            continue
        for c in bubble_centers(fig, k):
            if (abs(c[0] - (pt[0] - 0.10 * k)) <= 0.06 * k
                    and abs(c[1] - pt[1]) <= 0.05 * k):
                return True
    return False


def shape_findings(fig, spec, style=None):
    """gate-* / iec-gate-* 判据（吃最终墨迹），返回 finding 列表。"""
    style = gate_skins.normalize_skin(
        style if style is not None else spec.get("gate_style"))
    k = fig["sidecar"]["affine"]["k"]
    findings = []
    types = {str(item.get("name")): str(item.get("type") or "").upper()
             for item in spec.get("netlist") or []
             if str(item.get("type") or "").upper() in gate_skins.GATE_TYPES}

    def add(gid, gate, note):
        findings.append({"id": gid, "level": "blocker", "gate": gate,
                         "note": note})

    for name in sorted(types):
        t = types[name]
        if name not in fig["gates"]:
            continue
        rect = fig["gates"][name]
        geo = gate_skins.geometry(style, t)
        w, h = geo["w"], geo["h"]
        segs = _grid_segments(fig, rect, k)
        has_bubble, _bc = output_bubble(fig, name, k)
        fam, detail = classify(fig, name, style, k, has_bubble, body=(w, h))

        if style == "iec":
            # 矩形门墨迹由 parse_rects 读（TikZ rectangle 节点不一定落 <path>）
            hit_rect = any(all(abs(rr[i] - rect[i]) <= 2.0 for i in range(4))
                           for rr in fig.get("rects") or [])
            if not hit_rect:
                add("iec-gate-rect", name,
                    "门 %s 不是矩形（%s）" % (name, detail))
            # 只吃体**内**字形（margin 10%）：外框/位号贴着边界，混进来
            # 会把 "&A1F" 拼成非法运算符（MUT-D1 外套框时的假红）
            op = read_operator(fig, rect, k, margin=0.10)
            if op not in ("&", "≥1", "=1", "1"):
                add("iec-gate-op", name, "门 %s 体内无运算符（%r）" % (name, op))
        else:
            want = {"AND": "and", "NAND": "and", "OR": "or", "NOR": "or",
                    "XOR": "xor", "XNOR": "xor",
                    "NOT": "not", "BUFFER": "buffer"}[t]
            if fam != want:
                gid = {"and": "gate-and-shape", "or": "gate-or-shape",
                       "xor": "gate-xor-arc", "not": "gate-not-triangle",
                       "buffer": "gate-not-triangle"}[want]
                add(gid, name, "门 %s（%s）画成了 %s：%s"
                    % (name, t, fam, detail))
            # 体内符号：异形门不许再印 &/≥1/=1
            scale = k / 28.34645669
            for g in fig["glyphs"]:
                txt = str(g.get("text") or "")
                if (txt in ("&", "≥1", "=1")
                        and rect[0] <= g["pos"][0] <= rect[2]
                        and rect[1] <= g["pos"][1] <= rect[3]
                        and g["size"] >= 8.0 * scale):
                    add("gate-no-inner-symbol", name,
                        "门 %s 体内印了 %r（IEC 矩形门特征）" % (name, txt))
                    break

        want_bubble = t in gate_skins.BUBBLE_TYPES
        if want_bubble != has_bubble:
            add("gate-bubble" if style == "ansi" else "iec-gate-bubble", name,
                "门 %s（%s）反相泡=%s，应为 %s"
                % (name, t, "有" if has_bubble else "无",
                   "有" if want_bubble else "无"))

        # 引脚贴边：输入脚在槽位左边界（= 符号引线外端，OR/XOR 的 2u 内收
        # 由发射器引线补齐），输出脚在体右边/泡外缘；容差 TOL_EDGE 格。
        cy_slot = (rect[1] + rect[3]) / 2.0
        sy0 = cy_slot - geo["h"] * k / 2.0        # 皮肤高是格，须先折 pt
        if style != "ansi":
            continue        # IEC 的贴边口径由 D4 单独判，避免同一缺陷两次报
        pins = {str(p.get("pin")): (p["x"], p["y"])
                for p in fig["sidecar"].get("pins") or []
                if str(p.get("name")) == name}
        for pname, pt in pins.items():
            local = geo["pins"].get(pname)
            if local is None:
                continue
            want_x = rect[0] + (0.0 if pname != "out" else local[0]) * k
            # v1.11.0 S2b：SVG 的 y 轴与引擎行号方向相反（sidecar 标定
            # sign 可负），输入脚只要求落在**声明的两个输入高度之一**上；
            # x 仍按各自皮肤锚点严格判。
            want_ys = [sy0 + local[1] * k,
                       sy0 + (geo["h"] - local[1]) * k]
            if not any(abs(pt[1] - wy) <= TOL_EDGE * k for wy in want_ys) \
                    or abs(pt[0] - want_x) > TOL_EDGE * k:
                add("gate-pin-on-edge" if style == "ansi"
                    else "iec-gate-pin-on-edge", name,
                    "门 %s 脚 %s 在 (%.3f, %.3f) 格，应在 (%.3f, %.3f)"
                    % (name, pname,
                       (pt[0] - rect[0]) / k, (pt[1] - sy0) / k,
                       0.0 if pname != "out" else local[0], local[1]))
    return findings
