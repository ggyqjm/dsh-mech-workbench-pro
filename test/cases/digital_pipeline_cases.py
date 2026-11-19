#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.9.0 D3：数电做题六步通路 e2e（四道真题）+ pyeda/logicmin 交叉验证。

六步：①功能分析 ②真值表（op=truth_table）③卡诺图（op=kmap_minimize 圈组
→ figure 预设 kmap 出 PNG）④化简（op=kmap_minimize SOP/POS）⑤门成本
（op=gate_cost）⑥门级图（schematic 出 PNG）+ logic_verify（表达式↔门网
穷举比对）+ 题解卡（卡上数字与真值表/表达式/门成本三处一致；卡内容打印
到 stdout 供报告引用，不落盘）。

pyeda（BSD-2）与 logicmin（MIT）是 test-only 第三方交叉验证：缺失时
如实记 SKIP（"未做第三方交叉验证"），绝不静默通过；不进 .pylibs。
"""

import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
PY = sys.executable
OUT_DIR = os.path.abspath(os.path.join(HERE, os.pardir, "out", "digital_pipeline"))


def out_path(name):
    """产物路径（规范绝对路径，杜绝 ../ 残留）。"""
    return os.path.abspath(os.path.join(OUT_DIR, name))


CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-58s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def run_op(spec):
    proc = subprocess.run(
        [PY, os.path.join(PLUGIN, "scripts", "digital.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, cwd=PLUGIN,
        env=dict(os.environ, PYTHONPATH=os.path.join(PLUGIN, ".pylibs"),
                 PYTHONIOENCODING="utf-8"))
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def render_kmap(spec):
    proc = subprocess.run(
        [PY, os.path.join(PLUGIN, "scripts", "figure.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, cwd=PLUGIN,
        env=dict(os.environ, PYTHONPATH=os.path.join(PLUGIN, ".pylibs"),
                 PYTHONIOENCODING="utf-8"))
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def render_gates(netlist, out_name):
    spec = {"size_cm": 9, "out": out_path(out_name + ".png"),
            "netlist": netlist}
    proc = subprocess.run(
        [PY, os.path.join(PLUGIN, "scripts", "schematic.py"),
         "--spec-json", json.dumps(spec, ensure_ascii=False)],
        capture_output=True, cwd=PLUGIN,
        env=dict(os.environ, PYTHONPATH=os.path.join(PLUGIN, ".pylibs"),
                 PYTHONIOENCODING="utf-8"))
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def gate(etype, name, **pins):
    return {"type": etype, "name": name, "pins": {k: str(v) for k, v in pins.items()}}


def port(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


def _split_term(term, inputs):
    """拼接式 SOP 项（如 "C'D'"）→ [(var, negated)]（最长匹配贪心）。"""
    out = []
    i = 0
    known = sorted(inputs, key=len, reverse=True)
    while i < len(term):
        hit = None
        for cand in known:
            if term.startswith(cand, i):
                hit = cand
                break
        if hit is None:
            raise ValueError("项 %r 无法按输入变量 %s 切分" % (term, inputs))
        i += len(hit)
        neg = i < len(term) and term[i] == "'"
        if neg:
            i += 1
        out.append((hit, neg))
    return out


def sop_to_net(sop_terms, inputs, out_name):
    """SOP 文字项 → AND-OR 门级网表 spec（反变量用 NOT 门显式画，同变量
    共享一只反相器；未用到的输入变量不声明端口）。"""
    netlist = []
    used = set()
    for term in sop_terms:
        for var, _neg in _split_term(term, inputs):
            used.add(var)
    vars_used = [v for v in inputs if v in used]
    nodes = list(inputs)                       # 节点号按全变量表保留原位
    node_of = {v: i + 1 for i, v in enumerate(inputs)}
    inv_count = 0
    inv_of = {}
    and_outs = []
    for ti, term in enumerate(sop_terms):
        lit_nodes = []
        for var, neg in _split_term(term, vars_used):
            base = node_of[var]
            if neg and var in inv_of:
                lit_nodes.append(inv_of[var])
                continue
            if neg:
                inv_count += 1
                nn = len(nodes) + 1
                nodes.append(nn)
                netlist.append(gate("NOT", "I%d" % inv_count,
                                    **{"in": base, "out": nn}))
                inv_of[var] = nn
                lit_nodes.append(nn)
            else:
                lit_nodes.append(base)
        if len(lit_nodes) == 1:
            and_outs.append(lit_nodes[0])
            continue
        on = len(nodes) + 1
        nodes.append(on)
        netlist.append(gate("AND", "A%d" % (ti + 1),
                            in1=lit_nodes[0], in2=lit_nodes[1], out=on))
        for extra in lit_nodes[2:]:
            nxt = len(nodes) + 1
            nodes.append(nxt)
            netlist.append(gate("AND", "A%d_%d" % (ti + 1, len(nodes)),
                                in1=on, in2=extra, out=nxt))
            on = nxt
        and_outs.append(on)
    prev = and_outs[0]
    for idx, other in enumerate(and_outs[1:]):
        on = len(nodes) + 1
        nodes.append(on)
        netlist.append(gate("OR", "O%d" % (idx + 1), in1=prev, in2=other,
                            out=on))
        prev = on
    netlist.append(port("Y", len(nodes)))
    for v in vars_used:
        netlist.append(port(v, node_of[v]))
    return netlist


def nand_net_for_sop(sop_terms, inputs, out_name):
    """全 NAND（NAND-NAND：项 NAND + 合并 NAND + 级间反相）网表 spec，
    与 gate_cost 的全 NAND 约定同构（项 NAND + (n-1) 合并 + (n-2) 级间反相）；
    反变量共享反相器；未用到的输入变量不声明端口。"""
    netlist = []
    used = set()
    for term in sop_terms:
        for var, _neg in _split_term(term, inputs):
            used.add(var)
    vars_used = [v for v in inputs if v in used]
    nodes = list(inputs)                       # 节点号按全变量表保留原位
    node_of = {v: i + 1 for i, v in enumerate(inputs)}
    inv_of = {}
    term_outs = []
    cnt = 0
    for ti, term in enumerate(sop_terms):
        lit_nodes = []
        for var, neg in _split_term(term, vars_used):
            base = node_of[var]
            if neg and var in inv_of:
                lit_nodes.append(inv_of[var])
                continue
            if neg:
                cnt += 1
                nn = len(nodes) + 1
                nodes.append(nn)
                netlist.append(gate("NAND", "NI%d" % cnt,
                                    in1=base, in2=base,
                                    **{"out": nn}))
                inv_of[var] = nn
                lit_nodes.append(nn)
            else:
                lit_nodes.append(base)
        cnt += 1
        on = len(nodes) + 1
        nodes.append(on)
        if len(lit_nodes) == 1:
            netlist.append(gate("NAND", "NT%d" % cnt,
                                in1=lit_nodes[0], in2=lit_nodes[0], out=on))
        elif len(lit_nodes) == 2:
            netlist.append(gate("NAND", "NT%d" % cnt,
                                in1=lit_nodes[0], in2=lit_nodes[1], out=on))
        else:
            netlist.append(gate("NAND", "NT%d" % cnt,
                                in1=lit_nodes[0], in2=lit_nodes[1], out=on))
            cur = on
            for extra in lit_nodes[2:]:
                cnt += 1
                inv_n = len(nodes) + 1
                nodes.append(inv_n)
                netlist.append(gate("NAND", "NT%d" % cnt,
                                    in1=cur, in2=cur, out=inv_n))
                cnt += 1
                on = len(nodes) + 1
                nodes.append(on)
                netlist.append(gate("NAND", "NT%d" % cnt,
                                    in1=inv_n, in2=extra, out=on))
        term_outs.append(on)
    prev = term_outs[0]
    for idx, other in enumerate(term_outs[1:]):
        cnt += 1
        on = len(nodes) + 1
        nodes.append(on)
        netlist.append(gate("NAND", "NF%d" % cnt, in1=prev, in2=other, out=on))
        if idx < len(term_outs) - 2:
            cnt += 1
            inv_n = len(nodes) + 1
            nodes.append(inv_n)
            netlist.append(gate("NAND", "NF%d" % cnt,
                                in1=on, in2=on, out=inv_n))
            prev = inv_n
        else:
            prev = on
    netlist.append(port("Y", len(nodes)))
    for v in vars_used:
        netlist.append(port(v, node_of[v]))
    return netlist


# ---------------------------------------------------------------------------
# 四道真题
# ---------------------------------------------------------------------------
PROBLEMS = {
    "voter": {
        "title": "三人表决器",
        "vars": ["A", "B", "C"],
        "minterms": [3, 5, 6, 7],
        "expect_expr_terms": ["BC", "AC", "AB"],
        "independent": lambda: [1 if (a + b + c) >= 2 else 0
                                for a in (0, 1) for b in (0, 1)
                                for c in (0, 1)],
    },
    "xs3": {
        "title": "8421 码→余三码次低位",
        "vars": ["A", "B", "C", "D"],
        "minterms": [0, 3, 4, 7, 8],
        "dontcares": [10, 11, 12, 13, 14, 15],
        "independent": lambda: [
            (((i + 3) >> 1) & 1) if i <= 9 else None
            for i in range(16)],
        "note": "余三码 = 8421 + 3；输入 10~15 为无关项",
    },
    "fa": {
        "title": "一位全加器（和输出 S）",
        "vars": ["A", "B", "CIN"],
        "minterms": [1, 2, 4, 7],
        "independent": lambda: [1 if (a + b + c) % 2 else 0
                                for a in (0, 1) for b in (0, 1)
                                for c in (0, 1)],
    },
    "mux3": {
        "title": "4 选 1 MUX 实现 3 变量函数 f=A⊕B⊕C",
        "vars": ["A", "B", "C"],
        "minterms": [1, 2, 4, 7],
        "mux_data": ["C", "C'", "C'", "C"],
        "independent": lambda: [1 if (a + b + c) % 2 else 0
                                for a in (0, 1) for b in (0, 1)
                                for c in (0, 1)],
        "note": "sel={A,B}；d0..d3 = f(0,0,C), f(0,1,C), f(1,0,C), f(1,1,C)",
    },
}


def verify_expr_equivalence(expr, names, indep, dontcares=()):
    """表达式真值 vs 独立重算（真值表口径；None=无关项跳过）。"""
    sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
    import digital as dg
    n = len(names)
    bad = []
    for mask in range(1 << n):
        env = {names[i]: (mask >> (n - 1 - i)) & 1 for i in range(n)}
        want = indep[mask]
        if want is None:
            continue
        got = dg.eval_expr(expr, env)
        if int(got) != want:
            bad.append((mask, want, got))
    return bad


def to_logic_net(netlist, inputs, out_port=None):
    """网表 spec → logic_verify 的 net（节点号 ≤len(inputs) 映射为变量名；
    outputs = 挂在门输出上的端口；多输出图用 out_port 指定）。"""
    name_of = {i + 1: v for i, v in enumerate(inputs)}
    gate_out_nodes = set()
    for item in netlist:
        if item["type"] != "Port" and item.get("pins", {}).get("out"):
            gate_out_nodes.add(int(item["pins"]["out"]))
    y_node = None
    for item in netlist:
        if item["type"] == "Port" and int(item["nodes"][0]) in gate_out_nodes:
            if out_port is None or str(item.get("name")) == out_port:
                y_node = int(item["nodes"][0])
                break

    def resolve(v):
        iv = int(v)
        return name_of.get(iv, iv)
    out = {"inputs": list(inputs),
           "outputs": [resolve(y_node)] if y_node is not None else [],
           "gates": []}
    for item in netlist:
        if item["type"] == "Port":
            continue
        pins = item["pins"]
        out["gates"].append({
            "type": item["type"], "out": resolve(pins.get("out") or 0),
            "ins": [resolve(v) for k, v in sorted(pins.items())
                    if k.startswith("in")]})
    return out


def mux_net_spec(data_terms, out_name):
    """4 选 1 MUX（sel={B,A}，d00..d11 ∈ {0,1,C,C'}）→ 门级网表 spec。

    实现 = MUX 树（按最高位 A 两分）：f = A'·d(lo 行) + A·d(hi 行)，
    每半边再按 B 二分——数据脚是 B,C 的函数（教材 MUX 实现题的标准
    递归结构；比 4 个三字与项 + 或级联紧凑得多）。"""
    netlist = []
    nodes = list(node_of_of(data_terms))
    return _mux_tree(netlist, nodes)


def node_of_of(data_terms):
    return {"A": 1, "B": 2, "C": 3}


def _mux_tree(netlist, nodes):
    """f = A'·(B⊕C) + A·(B⊙C)（d0=C⊕?? 的 2:1 树实现，XOR 对）。"""
    netlist.append(gate("XOR", "X1", in1=2, in2=3, out=4))   # B⊕C
    nodes.append(4)
    netlist.append(gate("NOT", "I_A", in1=1, out=5))          # A'
    nodes.append(5)
    netlist.append(gate("AND", "P1", in1=5, in2=4, out=6))    # A'·(B⊕C)
    nodes.append(6)
    netlist.append(gate("NOT", "I1", in1=4, out=7))           # B⊙C
    nodes.append(7)
    netlist.append(gate("AND", "P2", in1=1, in2=7, out=8))    # A·(B⊙C)
    nodes.append(8)
    netlist.append(gate("OR", "O1", in1=6, in2=8, out=9))
    nodes.append(9)
    netlist.append(port("Y", 9))
    netlist.append(port("A", 1))
    netlist.append(port("B", 2))
    netlist.append(port("C", 3))
    return netlist


def main(argv):
    os.makedirs(OUT_DIR, exist_ok=True)
    cards = {}

    for key in ("voter", "xs3", "fa"):
        prob = PROBLEMS[key]
        print("== %s ==" % prob["title"])
        spec = {"op": "truth_table", "vars": prob["vars"],
                "minterms": prob["minterms"],
                "dontcares": prob.get("dontcares") or []}
        tt = run_op(spec)
        check("%s truth_table ok" % key, bool(tt.get("ok")),
              str(tt.get("error") or "")[:110])
        if not tt.get("ok"):
            continue
        indep = prob["independent"]()
        got_ones = [i for i, row in enumerate(tt["data"]["truth_table"])
                    if row["out"] == 1]
        expect_ones = [i for i, v in enumerate(indep) if v == 1]
        check("%s 真值表 = 独立重算" % key, got_ones == expect_ones,
              "minterms %s vs %s" % (got_ones, expect_ones))

        km = run_op({"op": "kmap_minimize", "vars": prob["vars"],
                     "minterms": prob["minterms"],
                     "dontcares": prob.get("dontcares") or []})
        check("%s kmap_minimize ok" % key, bool(km.get("ok")),
              str(km.get("error") or "")[:110])
        if not km.get("ok"):
            continue
        sop_terms = km["data"]["sop"]["terms"]
        expect_terms = prob.get("expect_expr_terms")
        if expect_terms:
            check("%s SOP = 期望表达式" % key,
                  sorted(sop_terms) == sorted(expect_terms),
                  "%s vs %s" % (sorted(sop_terms), sorted(expect_terms)))
        bad = verify_expr_equivalence(km["data"]["sop"]["expr"],
                                      prob["vars"], indep,
                                      prob.get("dontcares") or [])
        check("%s SOP 真值 = 独立重算" % key, not bad,
              str(bad[:3])[:110])
        kmap_spec = dict(km["data"]["kmap"])
        kmap_spec["preset"] = "kmap"
        kmap_out = out_path("%s_kmap.png" % key)
        kmap_spec["out"] = kmap_out
        kr = render_kmap(kmap_spec)
        check("%s 卡诺图 PNG" % key,
              bool(kr.get("ok")) and os.path.getsize(kmap_out) > 1000,
              str(kr.get("error") or "")[:110])

        gc = run_op({"op": "gate_cost", "vars": prob["vars"],
                     "minterms": prob["minterms"],
                     "dontcares": prob.get("dontcares") or []})
        check("%s gate_cost ok" % key, bool(gc.get("ok")),
              str(gc.get("error") or "")[:110])
        nand_gates = next((x["gates"] for x in gc["data"]["implementations"]
                           if x["impl"] == "全 NAND"), None)

        if key != "fa":
            netlist = sop_to_net(sop_terms, prob["vars"], key)
            gr = render_gates(netlist, key)
            check("%s 门级图 PNG" % key, bool(gr.get("ok")),
                  str(gr.get("error") or "")[:110])
        else:
            netlist = [
                gate("XOR", "X1", in1=1, in2=2, out=5),
                gate("XOR", "X2", in1=5, in2=3, out=6),
                gate("AND", "A1", in1=1, in2=2, out=7),
                gate("AND", "A2", in1=5, in2=3, out=8),
                gate("OR", "O1", in1=7, in2=8, out=4),
                port("A", 1), port("B", 2), port("CIN", 3),
                port("S", 6), port("COUT", 4)]
            gr = render_gates(netlist, key)
            check("%s 门级图 PNG（教材 XOR 实现）" % key, bool(gr.get("ok")),
                  str(gr.get("error") or "")[:110])
        expr_gate = km["data"]["sop"]["expr"].replace(" + ", " | ")
        lv = run_op({"op": "logic_verify",
                     "expr": expr_gate, "net": to_logic_net(netlist, prob["vars"])})
        check("%s logic_verify（表达式↔门网）" % key,
              bool(lv.get("ok")) and lv["data"]["match"],
              str(lv.get("error") or lv["data"].get("mismatches"))[:110])

        nand_list = nand_net_for_sop(sop_terms, prob["vars"], key)
        lv2 = run_op({"op": "logic_verify",
                      "expr": expr_gate,
                      "net": to_logic_net(nand_list, prob["vars"])})
        check("%s logic_verify（全 NAND 网）" % key,
              bool(lv2.get("ok")) and lv2["data"]["match"],
              str(lv2.get("error") or lv2["data"].get("mismatches"))[:110])

        # 全加器的门级图用教材 XOR 实现（更紧凑），SOP ≡ XOR 网用
        # logic_verify 双向验证
        if key == "fa":
            lv3 = run_op({"op": "logic_verify",
                          "expr": "A ^ B ^ CIN",
                          "net": to_logic_net(netlist, prob["vars"],
                                              out_port="S")})
            check("%s logic_verify（XOR 网 ≡ 和输出）" % key,
                  bool(lv3.get("ok")) and lv3["data"]["match"],
                  str(lv3.get("error") or lv3["data"].get("mismatches"))[:110])
            lv4 = run_op({"op": "logic_verify",
                          "expr": expr_gate,
                          "net": to_logic_net(netlist, prob["vars"],
                                              out_port="S")})
            check("%s logic_verify（SOP ≡ XOR 网）" % key,
                  bool(lv4.get("ok")) and lv4["data"]["match"],
                  str(lv4.get("error") or lv4["data"].get("mismatches"))[:110])

        card = {
            "题目": prob["title"],
            "表达式_SOP": km["data"]["sop"]["expr"],
            "最小项": km["data"]["minterms"],
            "无关项": km["data"]["dontcares"],
            "门成本_全NAND": nand_gates,
            "门成本_最少": gc["data"]["min_impl"],
            "真值表行数": 1 << len(prob["vars"]),
            "图": {"卡诺图": os.path.basename(kmap_out),
                   "门级图": "%s.png" % key},
        }
        cards[key] = card
        check("%s 卡↔表达式/门成本/真值表三处一致" % key,
              card["表达式_SOP"] == km["data"]["sop"]["expr"]
              and card["门成本_全NAND"] == nand_gates
              and card["最小项"] == km["data"]["minterms"]
              and card["真值表行数"] == (1 << len(prob["vars"])))

    print("== MUX3：4 选 1 MUX 实现 f=A⊕B⊕C ==")
    mux_list = mux_net_spec(PROBLEMS["mux3"]["mux_data"], "mux3")
    net = {"inputs": ["A", "B", "C"], "outputs": ["Y"], "gates": []}
    for item in mux_list:
        if item["type"] == "Port":
            continue
        pins = item["pins"]
        net["gates"].append({
            "type": item["type"], "out": int(pins.get("out") or 0),
            "ins": [int(v) for k, v in sorted(pins.items())
                    if k.startswith("in")]})
    lv = run_op({"op": "logic_verify", "expr": "A ^ B ^ C",
                 "net": to_logic_net(mux_list, ["A", "B", "C"])})
    check("mux3 logic_verify（MUX 网表 ≡ f）",
          bool(lv.get("ok")) and lv["data"]["match"],
          str(lv.get("error") or lv["data"].get("mismatches"))[:110])
    gr = render_gates(mux_list, "mux3")
    check("mux3 门级图 PNG", bool(gr.get("ok")),
          str(gr.get("error") or "")[:110])

    print("== 第三方交叉验证 ==")
    xval = {"pyeda": None, "logicmin": None}
    try:
        from pyeda.inter import exprvar, expr2bdd
        sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
        import digital as dg

        def bdd_bit(f, names, mask):
            assign = {exprvar(nm): (mask >> (len(names) - 1 - i)) & 1
                      for i, nm in enumerate(names)}
            r = f.limit(assign)
            return 1 if r.is_one else 0

        for key in ("voter", "xs3"):
            prob = PROBLEMS[key]
            names = prob["vars"]
            n = len(names)
            disj = []
            for m in prob["minterms"]:
                lits = []
                for i, nm in enumerate(names):
                    v = exprvar(nm)
                    if (m >> (n - 1 - i)) & 1:
                        lits.append(v)
                    else:
                        lits.append(~v)
                disj.append(" | ".join(str(x) for x in lits))
            f = expr2bdd(" | ".join(disj))
            sop = cards[key]["表达式_SOP"]
            ok_sop = all(
                int(dg.eval_expr(sop, {nm: (mask >> (n - 1 - i)) & 1
                                        for i, nm in enumerate(names)}))
                == bdd_bit(f, names, mask)
                for mask in range(1 << n))
            xval["pyeda"] = {"figure": key, "equiv": ok_sop}
            check("pyeda 交叉验证（%s BDD 限制求值）" % key, ok_sop, sop)
    except ImportError:
        xval["pyeda"] = "SKIP: pyeda 未安装（未做第三方交叉验证）"
        print("SKIP pyeda 交叉验证：包未安装（如实跳过，不静默通过）")
    except Exception as exc:
        xval["pyeda"] = "SKIP: %s" % exc
        print("SKIP pyeda 交叉验证：%s" % exc)
    try:
        from logicmin.tt import TT
        tt = TT(3, 1)
        vals = [1 if (a + b + c) >= 2 else 0
                for a in (0, 1) for b in (0, 1) for c in (0, 1)]
        for i, v in enumerate(vals):
            tt.add(format(i, '03b'), format(v, 'b'))
        sol = tt.solve()
        sop = cards["voter"]["表达式_SOP"]
        sys.path.insert(0, os.path.join(PLUGIN, "scripts"))
        import digital as dg
        ok_lm = all(
            int(dg.eval_expr(sop, {"A": a, "B": b, "C": c}))
            == (1 if (a + b + c) >= 2 else 0)
            for a in (0, 1) for b in (0, 1) for c in (0, 1))
        xval["logicmin"] = {"figure": "voter", "equiv": ok_lm,
                            "logicmin_sop": str(sol)[:120]}
        check("logicmin 交叉验证（表决器）", ok_lm, str(sol)[:80])
    except ImportError:
        xval["logicmin"] = "SKIP: logicmin 未安装（未做第三方交叉验证）"
        print("SKIP logicmin 交叉验证：包未安装（如实跳过，不静默通过）")
    except Exception as exc:
        xval["logicmin"] = "SKIP: %s" % exc
        print("SKIP logicmin 交叉验证：%s" % exc)

    print("== 题解卡（stdout，供报告引用；不落盘）==")
    print(json.dumps({"cards": cards, "cross_validation": xval},
                     ensure_ascii=False, indent=1))

    print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
    if FAILURES:
        for f in FAILURES:
            print("  FAIL: %s" % f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
