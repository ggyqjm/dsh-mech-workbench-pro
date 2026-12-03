#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.9.0 D1：数字门级图逻辑语义判据（E1–E5，任务书 §7.5）+ 变异 4 条。

E1  图上门类型 = spec 类型（SVG 运算符字形 data-text + 墨迹泡反推）；
E2  泡位置语义（输出脚/active_low 输入脚）；
E3  扇出必须打结点（黑点 ≥0.06 格；十字交叉无点即红）；
E4  真值等价预言机：从画出的图重建布尔网表（连通性取墨迹分量，门型取
    spec——E1 已单独保证"画的型 = spec 型"），穷举输入与期望真值表逐位
    比对；求值器 = scripts/digital.py 的 eval_comb/truth_table_comb
    （与 logic_verify op 共用，不写两套）；
E5  电源/地脚一致性（未声明就不许有）。

变异：MUT-E1 改字（只有 E1 红）、MUT-E2 泡挪输入（只有 E2 红）、
MUT-E3 删扇出黑点（只有 E3 红）、MUT-E4 栅极换型 AND→OR（E4 必须红）。
渲染走产品路径进程内执行；变异 monkey-patch，不进产品代码。
"""

import json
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

OUT_DIR = os.path.join(HERE, "..", "out", "digital")
MUT_DIR = os.path.join(OUT_DIR, "mut")
# v1.10.0 D4：规则实现已上移到 scripts/digital_electrical.py（单一真相源）。
# 本文件只保留断言与变异；从这里 import，不再各存一份。
from digital_electrical import (  # noqa: F401
    GATE, PORT, _tt, run_e1_e5, run_e6_e7, findings_of,
    _k, _gate_pins, _port_pins, _operator_text, _bubbles_near,
    _bubble_at_output, _bubble_at_input, _seq_blocks,
    _near_segments, _bubble_near_pin,
)

GATE_SET = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER")
BUBBLE_TYPES = ("NAND", "NOR", "XNOR", "NOT")

FIGURES = {
    "HA": {
        "spec": {"size_cm": 9, "netlist": [
            GATE("XOR", "G1", in1=1, in2=2, out=3),
            GATE("AND", "G2", in1=1, in2=2, out=4),
            PORT("A", 1), PORT("B", 2), PORT("S", 3), PORT("C", 4)]},
        "inputs": ["A", "B"], "outputs": ["S", "C"],
        "table": _tt(["A", "B"], ["S", "C"],
                     lambda e: {"S": e["A"] ^ e["B"], "C": e["A"] & e["B"]}),
    },
    "FA": {
        "spec": {"size_cm": 9, "netlist": [
            GATE("XOR", "X1", in1=1, in2=2, out=5),
            GATE("XOR", "X2", in1=5, in2=3, out=6),
            GATE("AND", "A1", in1=1, in2=2, out=7),
            GATE("AND", "A2", in1=5, in2=3, out=8),
            GATE("OR", "O1", in1=7, in2=8, out=4),
            PORT("A", 1), PORT("B", 2), PORT("CIN", 3),
            PORT("S", 6), PORT("COUT", 4)]},
        "inputs": ["A", "B", "CIN"], "outputs": ["S", "COUT"],
        "table": _tt(["A", "B", "CIN"], ["S", "COUT"],
                     lambda e: {"S": e["A"] ^ e["B"] ^ e["CIN"],
                                "COUT": (e["A"] & e["B"])
                                        | (e["CIN"] & (e["A"] ^ e["B"]))}),
    },
    "VOTER": {
        "spec": {"size_cm": 9, "netlist": [
            GATE("AND", "A1", in1=1, in2=2, out=5),
            GATE("AND", "A2", in1=2, in2=3, out=6),
            GATE("AND", "A3", in1=1, in2=3, out=7),
            GATE("OR", "O1", in1=5, in2=6, out=8),
            GATE("OR", "O2", in1=8, in2=7, out=4),
            PORT("A", 1), PORT("B", 2), PORT("C", 3), PORT("Y", 4)]},
        "inputs": ["A", "B", "C"], "outputs": ["Y"],
        "table": _tt(["A", "B", "C"], ["Y"],
                     lambda e: {"Y": 1 if (e["A"] + e["B"] + e["C"]) >= 2 else 0}),
    },
    "NAND_HA": {
        "spec": {"size_cm": 9, "netlist": [
            GATE("NAND", "G1", in1=1, in2=2, out=5),
            GATE("NAND", "G2", in1=1, in2=5, out=6),
            GATE("NAND", "G3", in1=2, in2=5, out=7),
            GATE("NAND", "G4", in1=6, in2=7, out=3),
            PORT("A", 1), PORT("B", 2), PORT("S", 3)]},
        "inputs": ["A", "B"], "outputs": ["S"],
        "table": _tt(["A", "B"], ["S"],
                     lambda e: {"S": e["A"] ^ e["B"]}),
    },
}


SEQ_FIGURES = {
    # 时序图都带一只 NOT（打破上下行墨迹对称——端点标定在完全对称的
    # 图上会平票拿错行，L3 金标准同款结构）。E6/E7 只判时序块本体。
    "DFF_NEG": {
        "spec": {"size_cm": 9, "clock": "negedge",
                 "hide_designators": ["U2"], "netlist": [
            GATE("DFF", "U1", d=1, clk=2, q=3, qn=4),
            GATE("NOT", "U2", **{"in": 4, "out": 5}),
            PORT("D", 1), PORT("CLK", 2), PORT("Q", 3), PORT("QN", 4),
            PORT("FB", 5)]},
    },
    "JK_POS": {
        "spec": {"size_cm": 9, "clock": "posedge", "netlist": [
            GATE("JKFF", "U1", j=1, k=2, clk=3, q=4, qn=5),
            GATE("NOT", "U2", **{"in": 5, "out": 6}),
            PORT("J", 1), PORT("K", 2), PORT("CLK", 3),
            PORT("Q", 4), PORT("QN", 5), PORT("FB", 6)]},
    },
    "CNT_CLR": {
        "spec": {"size_cm": 9, "clock": "posedge", "active_low": ["clr"],
                 "netlist": [
            GATE("COUNTER", "U1", clk=1, clr=2, q0=3, q1=4, q2=5, q3=6),
            GATE("NOT", "U2", **{"in": 6, "out": 7}),
            PORT("CLK", 1), PORT("CLR", 2), PORT("Q0", 3),
            PORT("Q1", 4), PORT("Q2", 5), PORT("Q3", 6), PORT("Q3N", 7)]},
    },
}

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def render_figure(fig_name, spec_overrides=None, mutators=(), out_dir=None):
    """变异必须传 out_dir=MUT_DIR：否则会把交付给人工复核的规范图覆盖成变异图。"""
    import schematic_tikz
    entry = FIGURES.get(fig_name) or SEQ_FIGURES[fig_name]
    spec = dict(entry["spec"])
    if spec_overrides:
        spec.update(spec_overrides)
    base = out_dir or OUT_DIR
    spec["out"] = os.path.join(base, fig_name + ".png")
    os.makedirs(base, exist_ok=True)
    applied = []
    for apply_fn, undo_fn in mutators:
        apply_fn()
        applied.append(undo_fn)
    try:
        res = schematic_tikz.render(spec)
    finally:
        for undo_fn in reversed(applied):
            undo_fn()
    return res, spec["out"]


# ---------------------------------------------------------------------------
# 变异
# ---------------------------------------------------------------------------
def mut_e1_op_text():
    """MUT-E1：把 AND 画成 OR（换形状族；两种皮肤都真红）。

    v1.10.0 T8：ANSI 异形体内没有运算符，旧的"改 & 为 ≥1"在异形下
    不改任何墨迹（变异失效）——改为在皮肤表出口换族，两套皮肤同一变异。
    """
    import gate_skins
    orig = gate_skins.geometry

    def patched(style, gtype):
        if str(gtype).upper() == "AND":
            return orig(style, "OR")
        return orig(style, gtype)

    gate_skins.geometry = patched

    def undo():
        gate_skins.geometry = orig
    return undo


def mut_e2_bubble_to_input():
    """MUT-E2：把 NAND 的泡从输出脚挪到输入脚 in1（泡心对准 in1 引脚行）。"""
    import gate_skins
    orig = gate_skins.geometry

    def patched(style, gtype):
        geo = orig(style, gtype)
        if str(gtype).upper() == "NAND":
            geo = dict(geo)
            bx, by = geo["pins"]["in1"] if "in1" in geo["pins"] \
                else geo["pins"]["in"]
            # 泡心落在输入脚外侧 2.5u（E2 输入泡窗口内），输出侧无泡
            geo["bubble"] = (bx - 2.5 * geo["unit"], by, 3.0 * geo["unit"])
        return geo

    gate_skins.geometry = patched

    def undo():
        gate_skins.geometry = orig
    return undo


def mut_e3_drop_fanout_dot():
    """MUT-E3：删掉 X1 扇出网的全部结点黑点（十字交叉无点即红的反例）。"""
    import schematic_grid as grid
    import schematic_labels as labels_layer

    spec = FIGURES["FA"]["spec"]
    nodes = [v for item in spec["netlist"] if item.get("pins")
             for v in item["pins"].values()]
    els = __import__("schematic_v2").parse_netlist(spec)
    drawing = grid.embed(els, spec, pitch=2.0)
    bbox = None
    for pts, net, _owner in drawing["wires"]:
        if str(net) == "5":
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if bbox is None:
                bbox = [min(xs), min(ys), max(xs), max(ys)]
            else:
                bbox = [min(bbox[0], min(xs)), min(bbox[1], min(ys)),
                        max(bbox[2], max(xs)), max(bbox[3], max(ys))]
    pad = 0.15
    box = (bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    orig = labels_layer.junction_dots

    def patched(drawing_arg, segs=None):
        return [p for p in orig(drawing_arg)
                if not (box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3])]
    labels_layer.junction_dots = patched

    def undo():
        labels_layer.junction_dots = orig
    return undo


def mut_e4_gate_swap(spec):
    """MUT-E4：把 A1 栅极换型 AND→OR（保持几何；E4 必须红）。"""
    netlist = []
    for item in spec["netlist"]:
        if item.get("name") == "A1":
            item = dict(item, type="OR")
        netlist.append(item)
    spec["netlist"] = netlist
    return spec


# ---------------------------------------------------------------------------
# E6/E7（时序电气，任务书 §7.6）——吃 SVG 墨迹
# ---------------------------------------------------------------------------
SEQ_TYPES = ("DFF", "JKFF", "TFF", "COUNTER", "DLATCH", "DLatch", "SRG")
SYNC_PIN_NAMES = ("en", "enable", "load", "ld")


def mut_e6_no_triangle():
    """MUT-E6：剥掉 DFF pin_defs 的 clk 标记（时钟三角消失）。"""
    import schematic_symbols as sym
    orig = sym.pin_defs

    def patched(kind):
        defs = orig(kind)
        out = []
        for d in defs:
            d2 = dict(d)
            flags = tuple(d2.get("flags") or ())
            if "clk" in flags:
                d2["flags"] = tuple(f for f in flags if f != "clk")
            out.append(d2)
        return out
    sym.pin_defs = patched

    def undo():
        sym.pin_defs = orig
    return undo


def mut_e6b_no_negedge_bubble():
    """MUT-E6b：negedge 的时钟泡去掉（极性泡全部不画）。"""
    import tikz_emit
    orig = tikz_emit._seq_bubble_positions

    def patched(blk, spec, terminals):
        return []
    tikz_emit._seq_bubble_positions = patched

    def undo():
        tikz_emit._seq_bubble_positions = orig
    return undo


def mut_e7_no_clr_bubble():
    """MUT-E7：CLR 的低有效泡去掉（极性泡全部不画）。"""
    return mut_e6b_no_negedge_bubble()


MUTATIONS = [
    ("MUT-E1", mut_e1_op_text, None, "E1", "FA"),
    ("MUT-E2", mut_e2_bubble_to_input, None, "E2", "NAND_HA"),
    ("MUT-E3", mut_e3_drop_fanout_dot, None, "E3", "FA"),
    ("MUT-E4", mut_e4_gate_swap, "spec", "E4", "FA"),
    ("MUT-E6", mut_e6_no_triangle, None, "E6", "DFF_NEG"),
    ("MUT-E6b", mut_e6b_no_negedge_bubble, None, "E6", "DFF_NEG"),
    ("MUT-E7", mut_e7_no_clr_bubble, None, "E7", "CNT_CLR"),
]


def main(argv):
    import digital_ink

    print("== 四张主图 × 两套皮肤：E1–E5 全 0 + E4 真值对照 ==")
    for style in ("ansi", "iec"):
        for fig_name in ("HA", "FA", "VOTER", "NAND_HA"):
            entry = FIGURES[fig_name]
            spec = dict(entry["spec"], gate_style=style)
            res, out = render_figure(fig_name, spec_overrides=spec)
            tag = "%s/%s" % (fig_name, style)
            if not res.get("ok"):
                check("%s 渲染 ok" % tag, False,
                      json.dumps(res.get("error") or "",
                                 ensure_ascii=False)[:110])
                continue
            check("%s 渲染 ok" % tag, True, "cell_cm=%.3f" % res["cell_cm"])
            fig = digital_ink.load_figure(out)
            findings, inferred, fanout = run_e1_e5(fig, spec, entry)
            for eid in ("E1", "E2", "E3", "E4", "E5"):
                hit = findings_of(findings, eid)
                check("%s %s=0" % (tag, eid), not hit,
                      "; ".join(f["note"] for f in hit)[:110] or "0")
            ok4 = findings_of(findings, "E4-OK")
            check("%s E4 真值对照" % tag, bool(ok4),
                  ok4[0]["note"] if ok4 else "无")
            if fig_name == "FA" and style == "ansi":
                check("E4 覆盖 8 组输入",
                      bool(ok4) and "8 组" in ok4[0]["note"],
                      ok4[0]["note"] if ok4 else "")
            check("%s PNG≥900px" % tag, res["width"] >= 900,
                  "%dpx" % res["width"])

    print("== 时序三图 × 两套皮肤：E6/E7 全 0 ==")
    for style in ("ansi", "iec"):
      for fig_name in ("DFF_NEG", "JK_POS", "CNT_CLR"):
        res, out = render_figure(
            fig_name, spec_overrides=dict(SEQ_FIGURES[fig_name]["spec"],
                                          gate_style=style))
        if not res.get("ok"):
            check("%s 渲染 ok" % fig_name, False,
                  json.dumps(res.get("error") or "", ensure_ascii=False)[:110])
            continue
        check("%s 渲染 ok" % fig_name, True, "cell_cm=%.3f" % res["cell_cm"])
        fig = digital_ink.load_figure(out)
        findings = run_e6_e7(fig, SEQ_FIGURES[fig_name]["spec"])
        for eid in ("E6", "E7"):
            hit = findings_of(findings, eid)
            check("%s %s=0" % (fig_name, eid), not hit,
                  "; ".join(f["note"] for f in hit)[:110] or "0")
        check("%s PNG≥900px" % fig_name, res["width"] >= 900,
              "%dpx" % res["width"])

    print("== 变异 7/7：真红且红在对应判据 ==")
    for mut_name, mut_fn, mode, target, fig_name in MUTATIONS:
        is_seq = fig_name in SEQ_FIGURES
        base_spec = (SEQ_FIGURES[fig_name] if is_seq
                     else FIGURES[fig_name])["spec"]
        used_spec = base_spec
        if mode == "spec":
            used_spec = mut_fn(dict(base_spec))
            res, out = render_figure(fig_name, out_dir=MUT_DIR, spec_overrides=used_spec)
        else:
            state = {}

            def apply_fn(fn=mut_fn, st=state):
                st["undo"] = fn()

            def undo_fn(st=state):
                if st.get("undo"):
                    st["undo"]()
                    st["undo"] = None
            res, out = render_figure(fig_name, out_dir=MUT_DIR, mutators=[(apply_fn, undo_fn)])
        if not res.get("ok"):
            check("%s 渲染" % mut_name, False,
                  json.dumps(res.get("error") or "", ensure_ascii=False)[:110])
            continue
        fig = digital_ink.load_figure(out)
        if is_seq:
            findings = run_e6_e7(fig, used_spec)
        else:
            findings, _inf, _fan = run_e1_e5(fig, used_spec, FIGURES[fig_name])
        tgt = findings_of(findings, target)
        others = [f for f in findings
                  if f["id"] != target and not f["id"].endswith("-OK")]
        check("%s 红在 %s" % (mut_name, target), len(tgt) > 0,
              "; ".join(f["note"] for f in tgt)[:110])
        check("%s 其余判据不红" % mut_name, not others,
              "; ".join("%s:%s" % (f["id"], f["note"]) for f in others)[:110])

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
