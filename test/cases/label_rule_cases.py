# -*- coding: utf-8 -*-
"""v1.11.0 M5：标签规则判据 `des-on-body` 与 `label-port-distance`。

口径（任务书 §2 M5 + §7 裁决）：
  * `des-on-body`（blocker）：位号/数值的文字框与任何器件/门体相交面积
    超过文字框面积 5% → 红；与任何**导线段**（含轨、地挂线、运放引线）
    的核心区相交 → 红。裁决明确要求覆盖"压导线"——CE 的 Q₁ 旧实现压在
    集电极竖线上（符号内部笔画，构造侧曾全盲），这类必须能被判出来。
  * `label-port-distance`（warning）：具名端口名文字框中心到端口中心
    >1.2 格 → 黄。
  * 电源标签（V/VAC/I）的位号/数值中心到自身符号中心 >1.2 格 → 黄
    （CE 的 VCC 12V 贴到 R2 旁即此病）。

数据源：`grid.embed` 的 drawing + `schematic_labels.place_labels` 的
计划盒——两个后端把同一个 pos 画在同一处（plan == render），标签几何
无须再解析 PDF；器件/门体/导线同样取自同一 drawing，保证判据与排版层
同源。变异走产品路径（monkeypatch place_labels 后重跑 render）。

用法：python test/cases/label_rule_cases.py
"""

import math
import os
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
for _p in (os.path.join(PLUGIN, "scripts"), os.path.join(PLUGIN, "tools"), HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic_labels as L          # noqa: E402
import schematic_grid as grid         # noqa: E402
import schematic_v2 as v2             # noqa: E402

CHECKS = 0
FAILURES = []

# 文字框与本体相交面积占比阈值（任务书 §2 M5：>5% 即 blocker）
BODY_RATIO = 0.05
# 端口名/电源标签到归属中心的最大距离（格）
PORT_MAX = 1.2
POWER_MAX = 1.2

_NON_RECT_BTYPES = {"U", "OPAMP", "SUM"}


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def _area_ratio(box, rect):
    """文字框与矩形相交面积 / 文字框面积。rect=(x0,y0,x1,y1)。"""
    bw = max(box[2] - box[0], 1e-9)
    bh = max(box[3] - box[1], 1e-9)
    ix = min(box[2], rect[2]) - max(box[0], rect[0])
    iy = min(box[3], rect[3]) - max(box[1], rect[1])
    if ix <= 0 or iy <= 0:
        return 0.0
    return (ix * iy) / (bw * bh)


def _bodies(drawing):
    """判据用的本体矩形（引擎坐标）。

    两端件 = body_rect（器件符号本体）；三端 Q/M/J = `_glyph_rect`
    （B..C/E 轴的字形墨迹核，不含大段引线空白）；其余块 = rect（画出的
    矩形边框）。U/SUM 的 rect 是含引脚/三角的分配区，不能当本体。
    """
    rects = [L._rect_xy(d["body_rect"]) for d in drawing.get("devices", [])]
    for b in drawing.get("blocks", []):
        bt = str(b.get("type") or "").upper()
        if bt in ("Q", "M", "J"):
            rects.append(L._glyph_rect(b))
        elif bt in _NON_RECT_BTYPES:
            continue
        else:
            rects.append(L._rect_xy(b["rect"]))
    return rects


def des_on_body(drawing, labels):
    """返回 [(owner, vis, 'body'|'wire', detail)]。"""
    rects = _bodies(drawing)
    segs = L.wire_segments(drawing, merge=True)
    hits = []
    for lb in labels:
        if lb["kind"] not in ("des", "val"):
            continue
        box = lb["box"]
        for r in rects:
            ratio = _area_ratio(box, r)
            if ratio > BODY_RATIO:
                hits.append((lb["owner"], lb["vis"], "body",
                             "%.2f%%" % (ratio * 100.0)))
                break
        else:
            bw = max(box[2] - box[0], 1e-9)
            bh = max(box[3] - box[1], 1e-9)
            ix0, iy0 = box[0] + bw * 0.15, box[1] + bh * 0.15
            ix1, iy1 = box[2] - bw * 0.15, box[3] - bh * 0.15
            for p1, p2 in segs:
                if L._seg_rect_hit(p1, p2, ix0, iy0, ix1, iy1):
                    hits.append((lb["owner"], lb["vis"], "wire",
                                 "穿盒核心区"))
                    break
    return hits


def label_port_distance(drawing, labels):
    """具名端口名中心 → 端口中心距离（格）> PORT_MAX 的列表。"""
    ports = drawing.get("ports") or []
    named = [p for p in ports if str(p.get("name") or "")
             and str(p["name"])[0].isalpha()]
    out = []
    by_owner = {lb["owner"]: lb for lb in labels if lb["kind"] == "port"}
    for p in named:
        name = str(p["name"])
        lb = by_owner.get(name)
        if lb is None:
            continue
        c = ((lb["box"][0] + lb["box"][2]) / 2.0,
             (lb["box"][1] + lb["box"][3]) / 2.0)
        dist = math.hypot(c[0] - float(p["pos"][0]),
                          c[1] - float(p["pos"][1]))
        if dist > PORT_MAX:
            out.append((name, round(dist, 3)))
    return out


def power_label_distance(drawing, labels):
    """电源符号（V/VAC/I）的位号/数值中心 → 符号中心 > POWER_MAX（格）。"""
    sources = {}
    for d in drawing.get("devices", []):
        if str(d.get("type") or "").upper() in ("V", "VAC", "I"):
            sources[d["name"]] = L._rect_center(d["body_rect"])
    out = []
    for lb in labels:
        if lb["kind"] not in ("des", "val"):
            continue
        c0 = sources.get(lb["owner"])
        if c0 is None:
            continue
        c = ((lb["box"][0] + lb["box"][2]) / 2.0,
             (lb["box"][1] + lb["box"][3]) / 2.0)
        dist = math.hypot(c[0] - c0[0], c[1] - c0[1])
        if dist > POWER_MAX:
            out.append((lb["owner"], lb["kind"], round(dist, 3)))
    return out


# ---------------------------------------------------------------------------
# 渲染 / 变异
# ---------------------------------------------------------------------------
def plan(spec):
    """spec → (drawing, labels)；与 render 走同一 place_labels。

    模板命中且注册了坐标表 → 用模板 drawing（与产品路径同一份）；
    否则走网格自动布局。
    """
    import schematic_templates
    drawing = None
    info = spec.get("_template_info") or {}
    if info.get("id"):
        drawing = schematic_templates.build_drawing(
            info["id"], info.get("params") or {})
    if drawing is None:
        elements = v2.parse_netlist(spec)
        drawing = grid.embed(elements, spec, pitch=2.0)
    return drawing, L.place_labels(drawing, spec)


def render(spec, name):
    import schematic_tikz
    import digital_gate_cases as dc
    spec = dict(spec)
    spec["out"] = os.path.join(dc.OUT_DIR, "label-mut", name + ".png")
    os.makedirs(os.path.dirname(spec["out"]), exist_ok=True)
    return schematic_tikz.render(spec), spec["out"]


def _patch_place(mutator):
    orig = L.place_labels

    def patched(drawing, spec=None, **kw):
        labels = orig(drawing, spec, **kw)
        mutator(drawing, labels)
        return labels

    L.place_labels = patched
    return lambda: setattr(L, "place_labels", orig)


def _force_des_on_body(drawing, labels):
    """MUT-G13：把第一个门/三端块的位号钉进本体中心。"""
    for lb in labels:
        if lb["kind"] != "des":
            continue
        for b in drawing.get("blocks", []):
            if str(b.get("name")) != lb["owner"]:
                continue
            r = L._rect_xy(b["rect"])
            cx, cy = (r[0] + r[2]) / 2.0, (r[1] + r[3]) / 2.0
            w = lb["box"][2] - lb["box"][0]
            h = lb["box"][3] - lb["box"][1]
            lb["box"] = [cx - w / 2.0, cy - h / 2.0,
                         cx + w / 2.0, cy + h / 2.0]
            lb["pos"] = (cx, cy)
            lb["anchor"] = "mut-body"
            return


def _move_port_up(drawing, labels):
    """MUT-G14：把第一个端口名整体上移 1.5 格（旧病形态）。"""
    for lb in labels:
        if lb["kind"] != "port":
            continue
        lb["box"] = [lb["box"][0], lb["box"][1] - 1.5,
                     lb["box"][2], lb["box"][3] - 1.5]
        lb["pos"] = (lb["pos"][0], lb["pos"][1] - 1.5)
        lb["anchor"] = "mut-up"
        return


CE = {"template": "ce_divider_bias",
      "params": {"VCC": 12, "RB1": "47k", "RB2": "10k", "RC": "3.3k",
                 "RE": "1k", "RL": "10k", "C1": "10u", "C2": "10u"},
      "out": "unused.png"}
INV = {"template": "inverting_amp",
       "params": {"VIN": 1, "R1": "1k", "RF": "10k", "RL": "2k"},
       "out": "unused.png"}


def main():
    import schematic_templates
    import digital_gate_cases as dc

    print("== des-on-body / label-port-distance / 电源标签贴符号 ==")
    cases = []
    for fig_name in ("FA", "HA"):
        for style in ("ansi", "iec"):
            spec = dict(dc.FIGURES[fig_name], gate_style=style)
            cases.append(("%s/%s" % (fig_name, style), spec))
    cases.append(("ce_divider_bias", schematic_templates.expand(dict(CE))))
    cases.append(("inverting_amp", schematic_templates.expand(dict(INV))))

    for tag, spec in cases:
        drawing, labels = plan(spec)
        hits = des_on_body(drawing, labels)
        check("%s des-on-body=0" % tag, not hits,
              "; ".join("%s(%s) %s %s" % h for h in hits[:3]) or "0")
        pbad = label_port_distance(drawing, labels)
        check("%s label-port-distance ≤1.2 格" % tag, not pbad,
              "; ".join("%s %.2f格" % p for p in pbad[:3]) or "0")
        sbad = power_label_distance(drawing, labels)
        check("%s 电源标签贴符号 ≤1.2 格" % tag, not sbad,
              "; ".join("%s.%s %.2f格" % s for s in sbad[:3]) or "0")

    print("== MUT-G13：位号压进本体 → des-on-body 必红 ==")
    undo = _patch_place(_force_des_on_body)
    try:
        drawing, labels = plan(dict(dc.FIGURES["FA"], gate_style="iec"))
    finally:
        undo()
    hits = des_on_body(drawing, labels)
    check("MUT-G13 被 des-on-body 抓住", bool(hits),
          "; ".join("%s(%s) %s %s" % h for h in hits[:2]) or "未抓住")

    print("== MUT-G14：端口名上移 1.5 格 → label-port-distance 必红 ==")
    undo = _patch_place(_move_port_up)
    try:
        drawing, labels = plan(dict(dc.FIGURES["FA"], gate_style="iec"))
    finally:
        undo()
    pbad = label_port_distance(drawing, labels)
    check("MUT-G14 被 label-port-distance 抓住", bool(pbad),
          "; ".join("%s %.2f格" % p for p in pbad[:2]) or "未抓住")

    print("== 产品渲染路径复验（变异注入后仍能出图并被抓）==")
    undo = _patch_place(_force_des_on_body)
    try:
        res, _out = render(dict(dc.FIGURES["FA"], gate_style="iec"),
                           "mut-g13")
    finally:
        undo()
    check("MUT-G13 渲染成功", bool(res.get("ok")),
          str(res.get("error") or res.get("page_cm"))[:110])

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
