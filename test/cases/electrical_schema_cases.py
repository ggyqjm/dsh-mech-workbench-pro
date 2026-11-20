#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v1.10.0 T8：模拟/数字两通道 `electrical` 统一 schema 用例。

钉死四件事：
  1. 两通道返回体的 electrical **键集合完全相同**（含 error_count/warning_count）；
  2. 每条 finding 有 scope ∈ {analog, digital}，severity ∈ 四档；
  3. 数字图 findings 空时字段不许省略（findings: []）；
  4. `strict_electrical=true` 时 blocker|error → ok=false + error.code；
     默认不阻断出图。

跑法：python test/cases/electrical_schema_cases.py
"""
import contextlib
import io
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
for _p in (SCRIPTS, HERE):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import schematic              # noqa: E402
import schematic_specs as S   # noqa: E402

FAILS = []
SEVERITIES = {"blocker", "error", "warning", "info"}


def check(name, cond, detail=""):
    if cond:
        print("PASS %s%s" % (name, (" | " + detail) if detail else ""))
    else:
        print("FAIL %s%s" % (name, (" | " + detail) if detail else ""))
        FAILS.append(name)
    return cond


def _product(spec, mutators=()):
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
    state = {}

    def apply_fn():
        state["undo"] = mut_fn()

    def undo_fn():
        if state.get("undo"):
            state["undo"]()
            state["undo"] = None
    return [(apply_fn, undo_fn)]


def _gate(etype, name, **pins):
    return {"type": etype, "name": name,
            "pins": {k: str(v) for k, v in pins.items()}}


def main():
    tmp = tempfile.mkdtemp()
    ok = True

    # ---- 1) 模拟通道（G1）----
    analog = dict(S.GOLDEN["G1"], size_cm=9, out=os.path.join(tmp, "a.png"))
    pa, _c = _product(analog)
    ea = pa.get("electrical") or {}

    # ---- 2) 数字通道（HA）----
    ha = {"size_cm": 9, "netlist": [
        _gate("XOR", "G1", in1=1, in2=2, out=3),
        _gate("AND", "G2", in1=1, in2=2, out=4),
        {"type": "Port", "name": "A", "nodes": ["1"]},
        {"type": "Port", "name": "B", "nodes": ["2"]},
        {"type": "Port", "name": "S", "nodes": ["3"]},
        {"type": "Port", "name": "C", "nodes": ["4"]},
    ], "out": os.path.join(tmp, "d.png")}
    pd, _c = _product(ha)
    ed = pd.get("electrical") or {}

    ok &= check("模拟/数字 electrical 键集合完全相同",
                set(ea) == set(ed),
                "analog=%s digital=%s" % (sorted(ea), sorted(ed)))
    ok &= check("两通道都有 error_count/warning_count",
                {"error_count", "warning_count"} <= set(ea) & set(ed),
                str(sorted(set(ea) & set(ed))))
    ok &= check("数字图 findings=[] 字段不省略", ed.get("findings") == [],
                json.dumps(ed, ensure_ascii=False)[:80])

    # ---- 3) scope / severity ----
    import digital_logic_cases as DL
    fa = dict(DL.FIGURES["FA"]["spec"], out=os.path.join(tmp, "fa.png"))
    pf, _c = _product(fa, mutators=_mutator(DL.mut_e3_drop_fanout_dot))
    edf = pf.get("electrical") or {}
    digital_scope = all(f.get("scope") == "digital"
                        for f in edf.get("findings") or [])
    ok &= check("数字 findings 的 scope 全为 digital", digital_scope,
                json.dumps((edf.get("findings") or [])[:1], ensure_ascii=False)[:90])
    ok &= check("所有 severity 落在四档内",
                all(f.get("severity") in SEVERITIES
                    for f in (ea.get("findings") or [])
                    + (edf.get("findings") or [])),
                str(sorted({f.get("severity")
                            for f in (edf.get("findings") or [])})))
    ok &= check("模拟 findings 的 scope 全为 analog",
                all(f.get("scope") == "analog"
                    for f in (ea.get("findings") or [])), "0 条时也成立")

    # ---- 4) strict 语义 ----
    # 可渲染的模拟 error 例：NC 脚被接（R4）——不改变拓扑，布局能吃
    tie = {"netlist": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": "5"},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": "1k"},
        {"type": "NC", "name": "NC1", "nodes": ["2"]},
    ], "open_ports": True, "out": os.path.join(tmp, "tie.png")}
    p1, c1 = _product(dict(tie))
    ok &= check("默认不阻断：R4 违规仍出图（ok=true / exit=0）",
                p1.get("ok") is True and c1 == 0,
                "ok=%r exit=%r" % (p1.get("ok"), c1))
    p2, c2 = _product(dict(tie, strict_electrical=True))
    _e2 = p2.get("error") if isinstance(p2.get("error"), dict) else {}
    ok &= check("strict_electrical：analog error → ok=false + electrical_error",
                p2.get("ok") is False
                and _e2.get("code") == "electrical_error",
                json.dumps(p2.get("error"), ensure_ascii=False)[:90])

    fd = dict(DL.FIGURES["FA"]["spec"], out=os.path.join(tmp, "fa_s.png"),
              strict_electrical=True)
    p3, c3 = _product(fd, mutators=_mutator(DL.mut_e3_drop_fanout_dot))
    _e3 = p3.get("error") if isinstance(p3.get("error"), dict) else {}
    ok &= check("strict_electrical：digital blocker → ok=false",
                p3.get("ok") is False
                and _e3.get("code") == "electrical_error",
                json.dumps(p3.get("error"), ensure_ascii=False)[:90])

    if FAILS:
        print("FAIL 共 %d 项：%s" % (len(FAILS), FAILS))
        return 1
    print("PASS electrical schema 统一（键集合/scope/severity/strict）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
