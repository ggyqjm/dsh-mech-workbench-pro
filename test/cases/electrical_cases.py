#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.10.0 电气检测用例（D1–D3）：误报清零 + 反例必检 + 产品返回体契约。

为什么有这个文件（前几棒的教训）：
- `netlist_erc` 在 v1.7.6 就写好了，但**没接进产品、没进门**，且在自家 42 张金标准上
  误报 11/34（把 open_ports 的开口端当悬空焊盘、把三态总线/框图当输出并联）。
- 本用例把三件事钉死：①金标准零违规 ②真错必检且 severity 正确 ③产品返回体恒有
  `electrical` 段（含 strict 阻断语义）。

跑法：
    python test/cases/electrical_cases.py            # 全部
    python test/cases/electrical_cases.py --selftest # 只跑内嵌自测
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
CASES = HERE
PY = sys.executable

for _p in (SCRIPTS, CASES):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import netlist_erc          # noqa: E402
import schematic_specs as S  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    global FAILS
    if cond:
        print("PASS %s%s" % (name, (" | " + detail) if detail else ""))
    else:
        print("FAIL %s%s" % (name, (" | " + detail) if detail else ""))
        FAILS.append(name)
    return cond


def _erc(spec):
    return netlist_erc.run_erc(spec)


def _field(spec):
    return netlist_erc.electrical_field(spec)


# ---------------------------------------------------------------------------
# 1) 金标准零违规（v1.9.1 上这里是 11 张红）
# ---------------------------------------------------------------------------
def case_goldens():
    dirty = []
    for name, spec in S.GOLDEN.items():
        if "netlist" not in spec:
            continue
        report = _erc(spec)
        if report["violations"]:
            dirty.append((name, [(v["rule"], v.get("severity"), v.get("nodes"))
                                 for v in report["violations"]]))
    return check("金标准 34 张网表图：error=0 且 warning=0", not dirty,
                 "违规=%d %s" % (len(dirty), dirty[:3]))


# ---------------------------------------------------------------------------
# 2) 反例必检（5 条；每条断言 id + severity）
# ---------------------------------------------------------------------------
def _gate(etype, name, **pins):
    return {"type": etype, "name": name, "pins": {k: str(v) for k, v in pins.items()}}


def _port(name, node):
    return {"type": "Port", "name": name, "nodes": [str(node)]}


def counter_cases():
    return [
        # (名字, spec, 期望 {rule: severity})
        ("两输出直连",
         {"netlist": [_gate("NAND", "G1", in1=1, in2=2, out=9),
                      _gate("NAND", "G2", in1=3, in2=4, out=9),
                      _port("A", 1), _port("B", 2), _port("C", 3), _port("D", 4)]},
         {"R1": "error"}),
        ("输入悬空",
         {"netlist": [_gate("NAND", "G1", in1=1, in2=2, out=3), _port("B", 2), _port("Y", 3)]},
         {"R2": "error"}),
        ("电源冲突",
         {"netlist": [{"type": "Rail", "name": "VCC5", "nodes": ["P"]},
                      {"type": "Rail", "name": "VCC12", "nodes": ["P"]}]},
         {"R3": "error"}),
        ("NC 脚被接",
         {"netlist": [_gate("NAND", "G1", in1=1, in2=2, out=9),
                      {"type": "NC", "name": "NC1", "nodes": ["9"]},
                      _port("A", 1), _port("B", 2)]},
         {"R4": "error"}),
        ("三态输出接地",
         {"netlist": [_gate("TRI", "G1", **{"in": 1, "out": 2, "en": 3}),
                      _port("A", 1), _port("E", 3),
                      {"type": "Rail", "name": "GND", "nodes": ["2"]}]},
         {"R5": "error"}),
        ("真悬空焊盘（无 open_ports）",
         {"netlist": [{"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "1k"},
                      {"type": "R", "name": "R2", "nodes": ["2", "3"], "value": "1k"}]},
         {"R6": "warning"}),
    ]


def case_counters():
    ok = True
    for name, spec, expect in counter_cases():
        field = _field(spec)
        got = {}
        for finding in field["findings"]:
            got.setdefault(finding["id"], finding["severity"])
        for rule, severity in expect.items():
            hit = got.get(rule)
            ok &= check("反例「%s」→ %s 被检出且 severity=%s" % (name, rule, severity),
                        hit == severity, "实得 %r" % (got,))
        # hint 必须非空（调用方要能照做）
        for finding in field["findings"]:
            ok &= check("反例「%s」%s 带 hint" % (name, finding["id"]),
                        bool(finding.get("hint")), finding.get("hint", "")[:30])
    return ok


# ---------------------------------------------------------------------------
# 3) 三态总线 / 框图不得误报（v1.9.1 的 2 张红）
# ---------------------------------------------------------------------------
def case_bus_and_block():
    ok = check("L2 三态总线：R1 不报", _field(S.GOLDEN["L2"])["ok"],
               json.dumps(_field(S.GOLDEN["L2"]), ensure_ascii=False)[:80])
    ok &= check("F3 框图：R1 不报", _field(S.GOLDEN["F3"])["ok"],
                json.dumps(_field(S.GOLDEN["F3"]), ensure_ascii=False)[:80])
    return ok


# ---------------------------------------------------------------------------
# 4) 返回体契约（产品路径）：恒有 electrical；strict 才阻断
# ---------------------------------------------------------------------------
def _run_product(spec):
    tmp = tempfile.mkdtemp()
    spec = dict(spec)
    spec["out"] = os.path.join(tmp, "o.png")
    path = os.path.join(tmp, "s.json")
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(spec, fh, ensure_ascii=False)
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run([PY, os.path.join(SCRIPTS, "schematic.py"), "--spec", path],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", env=env)
    try:
        return json.loads((proc.stdout or "").strip().splitlines()[-1]), proc.returncode
    except Exception:
        return {"_raw": (proc.stdout or "")[-300:], "_err": (proc.stderr or "")[-300:]}, proc.returncode


def case_contract():
    spec = dict(S.GOLDEN["G1"])
    spec["size_cm"] = 9
    payload, code = _run_product(spec)
    ok = check("产品路径（G1）返回体含 electrical", isinstance(payload.get("electrical"), dict),
               "keys=%s" % sorted(payload.get("electrical") or {}))
    elec = payload.get("electrical") or {}
    ok &= check("electrical 四键齐备（ok/checked/rules/findings）",
                set(elec) >= {"ok", "checked", "rules", "findings"}, str(sorted(elec)))
    ok &= check("金标准电气 ok=true 且 findings 为空",
                elec.get("ok") is True and elec.get("findings") == [],
                json.dumps(elec, ensure_ascii=False)[:90])
    ok &= check("金标准出图不受影响（ok=true / exit=0）",
                payload.get("ok") is True and code == 0, "exit=%r" % code)
    return ok


# ---------------------------------------------------------------------------
# 5) 数字判据接产品（v1.10.0 T1-A）：E1 型不符 / E3 缺扇出点 / E6 缺时钟三角
# ---------------------------------------------------------------------------
def _product_json(spec, mutators=()):
    """进程内走产品 main()（--spec-json），返回 (返回体, exit code)。

    变异用 monkey-patch 注入（不进产品代码）；用进程内调用才能让变异
    贯穿"渲染 → 判据 → 合并"全程。
    """
    import schematic
    applied = []
    for apply_fn, undo_fn in mutators:
        apply_fn()
        applied.append(undo_fn)
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            code = schematic.main(["--spec-json",
                                   json.dumps(spec, ensure_ascii=False)])
    finally:
        for undo_fn in reversed(applied):
            undo_fn()
    return json.loads(buf.getvalue().strip().splitlines()[-1]), code


def _mutator(mut_fn):
    """把"返回 undo 的变异函数"包成 (apply, undo) 对。"""
    state = {}

    def apply_fn():
        state["undo"] = mut_fn()

    def undo_fn():
        if state.get("undo"):
            state["undo"]()
            state["undo"] = None
    return [(apply_fn, undo_fn)]


def _digital_finding(payload, eid):
    elec = payload.get("electrical") or {}
    return [f for f in elec.get("findings") or [] if f.get("id") == eid]


def case_digital():
    import digital_logic_cases as DL
    import digital_ink
    import digital_electrical

    ok = True
    tmp = tempfile.mkdtemp()

    # 5.0 基线：数字图的 electrical 走同一出口，无违规时 findings=[]
    ha = dict(DL.FIGURES["HA"]["spec"])
    ha["out"] = os.path.join(tmp, "ha.png")
    payload, code = _product_json(ha)
    elec = payload.get("electrical") or {}
    ok &= check("数字图（HA）返回体 electrical 存在且 findings=[]",
                isinstance(payload.get("electrical"), dict)
                and elec.get("findings") == [] and elec.get("ok") is True,
                json.dumps(elec, ensure_ascii=False)[:90])
    ok &= check("数字图 rules 登记 E1–E7（E4 需真值表，产品路径不跑）",
                {"E1", "E2", "E3", "E5", "E6", "E7"} <= set(elec.get("rules") or []),
                str(elec.get("rules")))
    ok &= check("数字图出图不受影响（ok=true / exit=0）",
                payload.get("ok") is True and code == 0, "exit=%r" % code)

    # 5.1 E1：图门型 ≠ spec 门型（把 spec 的 G2 从 AND 改成 OR，图仍是 AND）
    fig = digital_ink.load_figure(ha["out"])
    wrong = dict(ha)
    wrong["netlist"] = [dict(item) for item in ha["netlist"]]
    for item in wrong["netlist"]:
        if item.get("name") == "G2":
            item["type"] = "OR"
    findings = digital_electrical.check_digital(fig, wrong)
    e1 = [f for f in findings if f["id"] == "E1"]
    ok &= check("E1 型不符：检出且 level=blocker",
                len(e1) == 1 and e1[0].get("level") == "blocker",
                "; ".join(f["note"] for f in e1)[:100] or "未检出")

    # 5.2 E3：删掉 FA 扇出网的结点黑点 → 产品 electrical 报 E3/blocker
    fa = dict(DL.FIGURES["FA"]["spec"])
    fa["out"] = os.path.join(tmp, "fa_e3.png")
    payload, code = _product_json(fa, mutators=_mutator(DL.mut_e3_drop_fanout_dot))
    hits = _digital_finding(payload, "E3")
    ok &= check("E3 缺扇出点：产品 electrical 检出且 severity=blocker",
                bool(hits) and all(f.get("severity") == "blocker" for f in hits),
                json.dumps(hits[:1], ensure_ascii=False)[:110])

    # 5.3 E6：剥掉 DFF 的 clk 标记（时钟三角消失）→ 报 E6/blocker
    dff = dict(DL.SEQ_FIGURES["DFF_NEG"]["spec"])
    dff["out"] = os.path.join(tmp, "dff_e6.png")
    payload, code = _product_json(dff, mutators=_mutator(DL.mut_e6_no_triangle))
    hits = _digital_finding(payload, "E6")
    ok &= check("E6 缺时钟三角：产品 electrical 检出且 severity=blocker",
                bool(hits) and all(f.get("severity") == "blocker" for f in hits),
                json.dumps(hits[:1], ensure_ascii=False)[:110])

    # 5.4 合并后的 finding 必须带 scope/hint（调用方能照做）
    payload, _code = _product_json(dict(DL.FIGURES["FA"]["spec"],
                                        out=os.path.join(tmp, "fa_e3b.png")),
                                   mutators=_mutator(DL.mut_e3_drop_fanout_dot))
    hits = _digital_finding(payload, "E3")
    ok &= check("数字 finding 带 scope=digital 且 hint 非空",
                bool(hits) and hits[0].get("scope") == "digital"
                and bool(hits[0].get("hint")),
                json.dumps(hits[:1], ensure_ascii=False)[:110])
    return ok


def main():
    print("== v1.10.0 电气检测用例 ==")
    ok = True
    ok &= case_goldens()
    ok &= case_counters()
    ok &= case_bus_and_block()
    if "--selftest" not in sys.argv:
        ok &= case_contract()
        ok &= case_digital()
    if FAILS:
        print("FAIL 共 %d 项未过：%s" % (len(FAILS), FAILS))
        return 1
    print("PASS 电气检测用例全过（金标准 0 违规 + 反例 6 组必检 + 总线/框图不误报 + 契约）")
    return 0


if __name__ == "__main__":
    sys.exit(main())