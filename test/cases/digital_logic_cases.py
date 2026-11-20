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
GATE_SET = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER")
BUBBLE_TYPES = ("NAND", "NOR", "XNOR", "NOT")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def GATE(etype, name, **pins):
    return {"type": etype, "name": name, "pins": {k: str(v) for k, v in pins.items()}}


def PORT(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


def _tt(inputs, outputs, fn):
    """期望真值表：[[输入位..., 输出位...], ...]（穷举 2^n）。"""
    rows = []
    n = len(inputs)
    for mask in range(2 ** n):
        env = {name: (mask >> (n - 1 - i)) & 1 for i, name in enumerate(inputs)}
        out = fn(env)
        rows.append([env[k] for k in inputs] + [out[k] for k in outputs])
    return rows


# 四张主图的 spec + 期望真值表（"这道题"的答案，独立于图）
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
        "spec": {"size_cm": 9, "clock": "negedge", "netlist": [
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


def _k(fig):
    return fig["sidecar"]["affine"]["k"]


def _gate_types(spec):
    out = {}
    for item in spec["netlist"]:
        t = str(item.get("type") or "").upper()
        if t in GATE_SET:
            out[str(item["name"])] = t
    return out


def _gate_pins(sidecar):
    """{gate: {pin: (x, y)}}（SVG pt，来自标定）。"""
    out = {}
    for p in sidecar.get("pins") or []:
        if str(p.get("pin")) in ("in1", "in2", "in", "out"):
            out.setdefault(str(p["name"]), {})[str(p["pin"])] = (p["x"], p["y"])
    return out


def _port_pins(sidecar):
    out = {}
    for p in sidecar.get("pins") or []:
        if str(p.get("pin")) == "1" and str(p.get("name")):
            out.setdefault(str(p["name"]), (p["x"], p["y"]))
    return out


def _operator_text(fig, rect, k):
    """门体内全尺寸字形的 data-text 拼接（x 序）。"""
    scale = k / 28.34645669
    gl = [g for g in fig["glyphs"]
          if rect[0] - 0.5 <= g["pos"][0] <= rect[2] + 0.5
          and rect[1] - 0.5 <= g["pos"][1] <= rect[3] + 0.5
          and g["size"] >= 8.0 * scale]
    gl.sort(key=lambda g: g["pos"][0])
    return "".join(g["text"] for g in gl)


def _bubbles_near(fig, box, k, comps=None):
    """盒（SVG pt 四元组）附近的墨迹小圆（r ∈ [0.03, 0.10] 格）。

    comps 给定时排除"结点黑点"——黑点（r=0.07 格）与泡（0.06 格）同尺寸
    带，靠位置语义区分：黑点坐在 ≥3 段端点的分叉上，泡坐在门体边上。
    """
    out = []
    for c in fig["svg_data"].get("circles") or []:
        r_cell = c["r"] / k
        if not (0.03 <= r_cell <= 0.10):
            continue
        if box[0] <= c["c"][0] <= box[2] and box[1] <= c["c"][1] <= box[3]:
            if comps is not None:
                pt = (round(c["c"][0], 2), round(c["c"][1], 2))
                if comps.end_count.get(pt, 0) >= 3:
                    continue
                # 半径 0.6pt 内的重数也算（端点取整尾差）
                near = sum(cnt for p, cnt in comps.end_count.items()
                           if abs(p[0] - c["c"][0]) <= 0.6
                           and abs(p[1] - c["c"][1]) <= 0.6)
                if near >= 3:
                    continue
            out.append(c)
    return out


def _bubble_at_output(fig, rect, k, comps=None):
    x1 = rect[2]
    cy = (rect[1] + rect[3]) / 2.0
    return [c for c in _bubbles_near(fig, (x1 - 0.02 * k, cy - 0.06 * k,
                                           x1 + 0.14 * k, cy + 0.06 * k),
                                     k, comps)]


def _bubble_at_input(fig, rect, pins, k, comps=None):
    """输入脚处的泡（E2：未声明 active_low 就不许有）。"""
    hits = []
    for tname, pt in sorted(pins.items()):
        if not tname.startswith("in"):
            continue
        box = (pt[0] - 0.14 * k, pt[1] - 0.06 * k,
               pt[0] + 0.02 * k, pt[1] + 0.06 * k)
        hits.extend(_bubbles_near(fig, box, k, comps))
    return hits


# ---------------------------------------------------------------------------
# E1–E5
# ---------------------------------------------------------------------------
def run_e1_e5(fig, spec, expected):
    findings = []
    k = _k(fig)
    import digital_ink
    comp = digital_ink.InkComponents(fig["svg_data"])
    gtypes = _gate_types(spec)
    gates = fig["gates"]
    gpin = _gate_pins(fig["sidecar"])
    pport = _port_pins(fig["sidecar"])

    # ---- E1：门类型（字形 + 泡 → 反推型）比对 spec ----
    inferred = {}
    for name, r in sorted(gates.items()):
        op = _operator_text(fig, r, k)
        op_norm = op.replace(" ", "")
        pins = gpin.get(name, {})
        has_bubble = bool(_bubble_at_output(fig, r, k, comp)
                          or _bubble_at_input(fig, r, pins, k, comp))
        table = {
            ("&", False): "AND", ("&", True): "NAND",
            ("≥1", False): "OR", ("≥1", True): "NOR",
            ("=1", False): "XOR", ("=1", True): "XNOR",
            ("1", False): "BUFFER", ("1", True): "NOT",
        }
        t = table.get((op_norm, has_bubble))
        inferred[name] = t
        if t is None:
            findings.append({"id": "E1", "level": "blocker", "gate": name,
                             "note": "门 %s 运算符 %r+泡=%s 无法反推门型"
                                     % (name, op_norm, has_bubble)})
        elif t != gtypes.get(name):
            findings.append({"id": "E1", "level": "blocker", "gate": name,
                             "note": "门 %s 画的型=%s，spec 型=%s"
                                     % (name, t, gtypes.get(name))})

    # ---- E2：泡位置语义 ----
    active_low = set()
    for item in spec["netlist"]:
        al = item.get("active_low") or []
        for tname in al:
            active_low.add("%s.%s" % (item.get("name"), tname))
    for name, r in sorted(gates.items()):
        t = gtypes.get(name, "")
        out_bubbles = _bubble_at_output(fig, r, k, comp)
        pins = gpin.get(name, {})
        in_bubbles = _bubble_at_input(fig, r, pins, k, comp)
        if t in BUBBLE_TYPES and not out_bubbles:
            findings.append({"id": "E2", "level": "blocker", "gate": name,
                             "note": "门 %s（%s）输出脚无反相泡" % (name, t)})
        if t not in BUBBLE_TYPES and out_bubbles:
            findings.append({"id": "E2", "level": "blocker", "gate": name,
                             "note": "门 %s（%s）输出脚不该有泡" % (name, t)})
        for tname, pt in sorted(pins.items()):
            if not tname.startswith("in"):
                continue
            declared = ("%s.%s" % (name, tname)) in active_low
            near = [c for c in _bubbles_near(
                fig, (pt[0] - 0.14 * k, pt[1] - 0.06 * k,
                      pt[0] + 0.02 * k, pt[1] + 0.06 * k), k, comp)]
            if near and not declared:
                findings.append({"id": "E2", "level": "blocker", "gate": name,
                                 "note": "门 %s 输入脚 %s 有泡但 spec 未声明 "
                                         "active_low" % (name, tname)})
            if declared and not near:
                findings.append({"id": "E2", "level": "blocker", "gate": name,
                                 "note": "门 %s 输入脚 %s 声明低有效但无泡"
                                         % (name, tname)})

    # ---- E3：扇出必须打结点（黑点 ≥0.06 格）----
    pin_owner = {}
    for name, pins in gpin.items():
        for tname, pt in pins.items():
            pin_owner[pt] = (name, tname)
    out_comp = {}
    in_comp = {}
    for name, pins in gpin.items():
        if "out" in pins:
            out_comp[name] = comp.component_at(pins["out"])
        for tname, pt in pins.items():
            if tname.startswith("in"):
                in_comp[(name, tname)] = comp.component_at(pt)
    fanout_of = {}
    for name, cid in out_comp.items():
        if cid is None:
            continue
        loads = [(g, t) for (g, t), c2 in in_comp.items()
                 if c2 == cid and g != name]
        fanout_of[name] = loads
        if len(loads) < 2:
            continue
        fp = comp.fork_point(cid, 3)
        dot_ok = False
        if fp is not None:
            for c in fig["svg_data"].get("circles") or []:
                r_cell = c["r"] / k
                if 0.05 <= r_cell <= 0.12 and \
                        abs(c["c"][0] - fp[0]) <= 0.2 * k and \
                        abs(c["c"][1] - fp[1]) <= 0.2 * k:
                    dot_ok = True
                    break
        if not fp:
            findings.append({"id": "E3", "level": "blocker", "gate": name,
                             "note": "门 %s 输出扇出 %d 路但墨迹无 ≥3 端点"
                                     "分叉" % (name, len(loads))})
        elif not dot_ok:
            findings.append({"id": "E3", "level": "blocker", "gate": name,
                             "note": "门 %s 扇出 %d 路分叉处无结点黑点"
                                     % (name, len(loads))})

    # ---- E4：真值等价（连通性=墨迹分量；门型=spec，E1 已单独把关）----
    inputs = expected["inputs"]
    outputs = expected["outputs"]
    port_comp = {}
    for pname, pt in pport.items():
        port_comp[pname] = comp.component_at(pt)
    out_set = set()
    in_ports, out_ports = [], []
    for pname, cid in port_comp.items():
        if cid is None:
            continue
        driven = any(c2 == cid for c2 in out_comp.values())
        if driven:
            out_ports.append(pname)
            out_set.add(cid)
        else:
            in_ports.append(pname)
    net = {"inputs": [], "outputs": [], "gates": []}
    for pname in inputs:
        if pname in in_ports:
            net["inputs"].append(port_comp[pname])
    for pname in outputs:
        if pname in out_ports:
            net["outputs"].append(port_comp[pname])
    for name, t in sorted(gtypes.items()):
        pins = gpin.get(name, {})
        if "out" not in pins:
            continue
        ins = []
        for tname in ("in1", "in2", "in"):
            if tname in pins:
                ins.append(in_comp.get((name, tname)))
        net["gates"].append({"type": t, "out": out_comp.get(name), "ins": ins})
    if len(net["inputs"]) != len(inputs) or len(net["outputs"]) != len(outputs) \
            or any(n is None for n in net["inputs"] + net["outputs"]) \
            or any(g["out"] is None or any(i is None for i in g["ins"])
                   for g in net["gates"]):
        findings.append({"id": "E4", "level": "blocker", "gate": "-",
                         "note": "墨迹重建网表不完整（输入 %d/%d，输出 %d/%d）"
                                 % (len(net["inputs"]), len(inputs),
                                    len(net["outputs"]), len(outputs))})
    else:
        try:
            import digital as _dg
            rows = _dg.truth_table_comb(net)
            got = [[*a, *b] for a, b in rows]
            if got != expected["table"]:
                bad = [(i, e, g) for i, (e, g) in
                       enumerate(zip(expected["table"], got)) if e != g]
                findings.append({"id": "E4", "level": "blocker", "gate": "-",
                                 "note": "真值不符 %d/%d 行（首错行 %d：期望 %s 实际 %s）"
                                         % (len(bad), len(expected["table"]),
                                            bad[0][0], bad[0][1], bad[0][2])
                                 if bad else "真值表行数不一致"})
            else:
                findings.append({"id": "E4-OK", "level": "info", "gate": "-",
                                 "note": "%d 组输入全对" % len(got)})
        except Exception as exc:
            findings.append({"id": "E4", "level": "blocker", "gate": "-",
                             "note": "求值失败：%s" % exc})

    # ---- E5：电源/地脚一致性（未声明就不许有）----
    power_names = ("vcc", "vdd", "gnd", "vss", "v ee", "vee")
    if not (spec.get("power_pins") or spec.get("power")):
        for name, pins in gpin.items():
            for tname in pins:
                if tname.lower() in power_names:
                    findings.append({"id": "E5", "level": "high", "gate": name,
                                     "note": "spec 未声明电源脚但门 %s 画了 %s"
                                             % (name, tname)})
    else:
        nets = set()
        for name, pins in gpin.items():
            for tname in ("vcc", "gnd"):
                if tname in pins:
                    nets.add(str(fig["sidecar"] and ""))  # 占位：节点一致性由 node_map 查
        findings.append({"id": "E5-info", "level": "info", "gate": "-",
                         "note": "声明电源脚的一致性走 node_map 同网检查（本批图未声明）"})
    return findings, inferred, fanout_of


def findings_of(findings, eid):
    return [f for f in findings if f["id"] == eid]


# ---------------------------------------------------------------------------
# 变异
# ---------------------------------------------------------------------------
def mut_e1_op_text():
    """MUT-E1：把 AND 的运算符字形改成 ≥1（图几何不变，只改字）。"""
    import tikz_emit
    orig = tikz_emit._GATE_OP_TEX["AND"]
    tikz_emit._GATE_OP_TEX["AND"] = "$\\geq 1$"

    def undo():
        tikz_emit._GATE_OP_TEX["AND"] = orig
    return undo


def mut_e2_bubble_to_input():
    """MUT-E2：把 NAND 的泡从输出脚挪到输入脚 in1（泡心对准 in1 引脚行）。"""
    import tikz_emit

    def patched(rect, cy):
        import schematic_grid
        d = schematic_grid.GATE_BUBBLE_D
        return (rect[0] - d / 2.0, cy - 0.15)
    orig = tikz_emit._gate_bubble_center
    tikz_emit._gate_bubble_center = patched

    def undo():
        tikz_emit._gate_bubble_center = orig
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


def _seq_blocks(fig):
    """sidecar block_borders 里的时序块：{name: (rect, type)}。"""
    out = {}
    for e in fig["sidecar"].get("block_borders") or []:
        t = str(e.get("type") or "").upper()
        if t in SEQ_TYPES:
            r = e["rect"]
            out[str(e.get("name") or "")] = ((r[0], r[1], r[0] + r[2],
                                              r[1] + r[3]), t)
    return out


def _near_segments(fig, tpos, radius_pt):
    """两端都落在 tpos 半径内的墨迹段。"""
    out = []
    for seg in fig["svg_data"].get("segments") or []:
        if all(abs(p[0] - tpos[0]) <= radius_pt
               and abs(p[1] - tpos[1]) <= radius_pt
               for p in (seg["p1"], seg["p2"])):
            out.append(seg)
    return out


def _bubble_near_pin(fig, tpos, k):
    """端子附近（≤0.14 格）的极性泡圆（排除结点黑点——分叉重数 ≥3）。"""
    import digital_ink
    comps = getattr(fig, "_comps", None)
    if comps is None:
        comps = digital_ink.InkComponents(fig["svg_data"])
        fig["_comps"] = comps
    hits = []
    for c in fig["svg_data"].get("circles") or []:
        r_cell = c["r"] / k
        if not (0.04 <= r_cell <= 0.10):
            continue
        if abs(c["c"][0] - tpos[0]) <= 0.14 * k \
                and abs(c["c"][1] - tpos[1]) <= 0.14 * k:
            pt = (round(c["c"][0], 2), round(c["c"][1], 2))
            near = sum(cnt for p, cnt in comps.end_count.items()
                       if abs(p[0] - c["c"][0]) <= 0.6
                       and abs(p[1] - c["c"][1]) <= 0.6)
            if near >= 3:
                continue
            hits.append(c)
    return hits


def run_e6_e7(fig, spec):
    """E6 时钟沿极性 + E7 异步端极性。返回 findings。"""
    findings = []
    k = _k(fig)
    clock = str(spec.get("clock") or "posedge").lower()
    active_low = set(spec.get("active_low") or [])
    gpin = {}
    for p in fig["sidecar"].get("pins") or []:
        nm = str(p.get("name") or "")
        pn = str(p.get("pin") or "")
        if nm and pn:
            gpin.setdefault(nm, {})[pn] = (p["x"], p["y"])
    for name, (rect, t) in sorted(_seq_blocks(fig).items()):
        pins = gpin.get(name, {})
        if "clk" not in pins:
            findings.append({"id": "E6", "level": "blocker", "gate": name,
                             "note": "时序块 %s 无 clk 端子" % name})
            continue
        tpos = pins["clk"]
        bcx = (rect[0] + rect[2]) / 2.0
        bcy = (rect[1] + rect[3]) / 2.0
        axis = ((bcx - tpos[0]) ** 2 + (bcy - tpos[1]) ** 2) ** 0.5 or 1.0
        ax, ay = (bcx - tpos[0]) / axis, (bcy - tpos[1]) / axis
        # E6：时钟三角 = 近端存在与钟轴垂直的基边段（三角底边沿体边）
        tri = False
        for seg in _near_segments(fig, tpos, 0.3 * k):
            dx = seg["p2"][0] - seg["p1"][0]
            dy = seg["p2"][1] - seg["p1"][1]
            ln = (dx * dx + dy * dy) ** 0.5
            if ln < 1e-6:
                continue
            if abs(dx / ln * ax + dy / ln * ay) < 0.7:
                tri = True
                break
        if not tri:
            findings.append({"id": "E6", "level": "blocker", "gate": name,
                             "note": "块 %s 时钟脚无三角标记" % name})
        bubbles = _bubble_near_pin(fig, tpos, k)
        if clock == "negedge" and not bubbles:
            findings.append({"id": "E6", "level": "blocker", "gate": name,
                             "note": "块 %s clock=negedge 但时钟脚无反相泡"
                                     % name})
        if clock == "posedge" and bubbles:
            findings.append({"id": "E6", "level": "blocker", "gate": name,
                             "note": "块 %s clock=posedge 但时钟脚有泡"
                                     % name})
        # E7：声明低有效的脚必须有泡；未声明输入脚不许有泡
        for tname, ptp in sorted(pins.items()):
            if tname == "clk" or tname.startswith("q"):
                continue      # clk 归 E6；输出脚（qn 反相）不归 E7
            declared = tname in active_low
            has = bool(_bubble_near_pin(fig, ptp, k))
            if declared and not has:
                findings.append({"id": "E7", "level": "blocker", "gate": name,
                                 "note": "块 %s 脚 %s 声明低有效但无泡"
                                         % (name, tname)})
            if not declared and has:
                findings.append({"id": "E7", "level": "blocker", "gate": name,
                                 "note": "块 %s 脚 %s 未声明低有效但有泡"
                                         % (name, tname)})
    return findings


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

    print("== 四张主图：E1–E5 全 0 + E4 真值对照 ==")
    for fig_name in ("HA", "FA", "VOTER", "NAND_HA"):
        entry = FIGURES[fig_name]
        res, out = render_figure(fig_name)
        if not res.get("ok"):
            check("%s 渲染 ok" % fig_name, False,
                  json.dumps(res.get("error") or "", ensure_ascii=False)[:110])
            continue
        check("%s 渲染 ok" % fig_name, True, "cell_cm=%.3f" % res["cell_cm"])
        fig = digital_ink.load_figure(out)
        findings, inferred, fanout = run_e1_e5(fig, entry["spec"], entry)
        for eid in ("E1", "E2", "E3", "E4", "E5"):
            hit = findings_of(findings, eid)
            check("%s %s=0" % (fig_name, eid), not hit,
                  "; ".join(f["note"] for f in hit)[:110] or "0")
        ok4 = findings_of(findings, "E4-OK")
        check("%s E4 真值对照" % fig_name, bool(ok4),
              ok4[0]["note"] if ok4 else "无")
        if fig_name == "FA":
            check("E4 覆盖 8 组输入", bool(ok4) and "8 组" in ok4[0]["note"],
                  ok4[0]["note"] if ok4 else "")
        check("%s PNG≥900px" % fig_name, res["width"] >= 900,
              "%dpx" % res["width"])

    print("== 时序三图：E6/E7 全 0 ==")
    for fig_name in ("DFF_NEG", "JK_POS", "CNT_CLR"):
        res, out = render_figure(fig_name)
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
