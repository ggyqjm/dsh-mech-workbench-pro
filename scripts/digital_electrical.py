#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""数字门级图的电气/逻辑规则（v1.10.0 D4：从 test 层上移到产品层）。

单一真相源：本模块是唯一实现；`test/cases/digital_logic_cases.py` 只做断言与变异，
从本模块 import，不再各存一份（避免漂移——历史教训：判据两处各写必然分叉）。

入口：
    check_digital(fig, spec) -> [finding, ...]
        fig 需含 `svg_data`（渲染后 SVG 文本）、`gates`（name->rect）、`sidecar`（布局数据）
        spec 为原始 spec dict
    finding = {"id": "E1".."E7", "level": "blocker|high|info", "gate": name, "note": str}

E1 门型一致 / E2 反相泡语义 / E3 扇出必须打点 / E4 真值等价 / E5 电源脚一致性
E6 时钟沿极性 / E7 异步端极性
"""

import re

import digital_ink

# 门型集合与泡型集合（与 test 层同一口径，v1.9.0 §7.5）
GATE_SET = ("AND", "NAND", "OR", "NOR", "XOR", "XNOR", "NOT", "BUFFER")
BUBBLE_TYPES = ("NAND", "NOR", "XNOR", "NOT")
SEQ_TYPES = ("DFF", "JKFF", "TFF", "COUNTER", "DLATCH", "DLatch", "SRG")

# 产品返回体里的处置话术（v1.10.0 T1-A）：与模拟侧 ERC_HINTS 同一定位——
# 调用方（LLM/用户）要能照着 hint 改，而不是只看到"不一致"。
E_HINTS = {
    "E1": "图上门型与 spec 不符：按 spec 的 AND/NAND/OR/NOR/XOR/XNOR/NOT/BUFFER 重画",
    "E2": "反相泡语义不符：输出泡只属于 NAND/NOR/XNOR/NOT；输入泡必须先声明 active_low",
    "E3": "输出扇出 ≥2 路时必须在分叉点打结点黑点（十字交叉无点 = 未连接）",
    "E4": "画的图与这道题的真值表不等价：按真值表改接线或门型",
    "E5": "门画了电源/地脚但 spec 未声明：去掉该脚，或补 power_pins 声明",
    "E6": "时钟沿极性不符：negedge 要有时钟泡、posedge 不要；时钟脚必须有三角标记",
    "E7": "异步端（CLR/PRE）低有效要在脚上画泡，并在 spec.active_low 里声明",
}


def check_digital(fig, spec, expected=None):
    """跑 E1–E7，返回 finding 列表（不抛异常；单条失败记 E-err）。"""
    findings = []
    for runner in (run_e1_e5, run_e6_e7):
        try:
            if runner is run_e1_e5:
                got = run_e1_e5(fig, spec, expected)[0]
            else:
                got = run_e6_e7(fig, spec)
            findings.extend(got or [])
        except Exception as exc:  # 规则自身出错不许拖累出图
            findings.append({"id": "E-err", "level": "info", "gate": "-",
                             "note": "%s: %s" % (type(exc).__name__, exc)})
    return findings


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
        # v1.11.0 S5：泡半径按皮肤是 0.06（IEC）/0.084（ANSI）格；窗口收窄
        # 到 [0.05,0.09]——结点黑点（2.6pt，小图折算可到 0.11 格）不再被
        # 误认成输入反相泡（FA 的 E1/E2 实测）。
        if not (0.05 <= r_cell <= 0.09):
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
    # 窗口左伸到 -0.08 格：ANSI 异形比占位槽窄（AND 0.84 vs 1.0），泡心在
    # 槽右边界内侧约 5u；IEC 矩形泡心在外侧 +0.06 格。两端都覆盖。
    return [c for c in _bubbles_near(fig, (x1 - 0.08 * k, cy - 0.06 * k,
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

    # ---- E1：门类型（异形看形状、IEC 看体内运算符 + 泡 → 反推型）比对 spec ----
    # v1.10.0 T8：ANSI 异形体内没有运算符，字形反推整条失效；统一交给
    # gate_shape.classify（单一实现，判据与 E1 不分叉）。
    import gate_shape
    _fam_type = {("and", False): "AND", ("and", True): "NAND",
                 ("or", False): "OR", ("or", True): "NOR",
                 ("xor", False): "XOR", ("xor", True): "XNOR",
                 ("not", True): "NOT", ("buffer", False): "BUFFER"}
    inferred = {}
    for name, r in sorted(gates.items()):
        pins = gpin.get(name, {})
        has_bubble = bool(_bubble_at_output(fig, r, k, comp)
                          or _bubble_at_input(fig, r, pins, k, comp))
        try:
            import gate_skins
            _geo = gate_skins.geometry(spec.get("gate_style"), gtypes.get(name))
            _body = (_geo["w"], _geo["h"])
        except Exception:
            _body = None
        fam, detail = gate_shape.classify(
            fig, name, spec.get("gate_style"), k, has_bubble, body=_body)
        t = _fam_type.get((fam, has_bubble))
        inferred[name] = t
        if t is None:
            findings.append({"id": "E1", "level": "blocker", "gate": name,
                             "note": "门 %s 无法反推门型（%s）" % (name, detail)})
        elif t != gtypes.get(name):
            findings.append({"id": "E1", "level": "blocker", "gate": name,
                             "note": "门 %s 画的型=%s，spec 型=%s（%s）"
                                     % (name, t, gtypes.get(name), detail)})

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
        # v1.11.0 S11：fork_point 只返回"第一个 ≥3 端点"，对绘制顺序敏感
        # （合并共线段后可能先撞到门输出脚——那里按 S5 不画点）。改为取
        # 该分量**全部**非门端子分叉点，每个都必须在墨迹里有结点黑点。
        def _is_gate_pin(p):
            return any(abs(p[0] - q[0]) <= 0.01 and abs(p[1] - q[1]) <= 0.01
                       for q in pin_owner)

        fps = [p for p in comp.fork_points(cid, 3) if not _is_gate_pin(p)]
        if not fps:
            fp0 = comp.fork_point(cid, 3)
            fps = [fp0] if fp0 is not None else []
        missing = []
        for fp in fps:
            dot_ok = False
            for c in fig["svg_data"].get("circles") or []:
                r_cell = c["r"] / k
                if 0.05 <= r_cell <= 0.12 and \
                        abs(c["c"][0] - fp[0]) <= 0.2 * k and \
                        abs(c["c"][1] - fp[1]) <= 0.2 * k:
                    dot_ok = True
                    break
            if not dot_ok:
                missing.append(fp)
        if not fps:
            findings.append({"id": "E3", "level": "blocker", "gate": name,
                             "note": "门 %s 输出扇出 %d 路但墨迹无 ≥3 端点"
                                     "分叉" % (name, len(loads))})
        elif missing:
            findings.append({"id": "E3", "level": "blocker", "gate": name,
                             "note": "门 %s 扇出 %d 路分叉处无结点黑点"
                                     % (name, len(loads))})

    # ---- E4：真值等价（连通性=墨迹分量；门型=spec，E1 已单独把关）----
    # 产品路径（T1-A）只有图没有"这道题的答案"：expected=None 时 E4 无从判定，
    # 明确跳过而不是记 E-err（E4 的证伪性仍由 test 侧带真值表的调用保证）。
    if expected is not None:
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
            net["gates"].append({"type": t, "out": out_comp.get(name),
                                 "ins": ins})
        if len(net["inputs"]) != len(inputs) \
                or len(net["outputs"]) != len(outputs) \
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


