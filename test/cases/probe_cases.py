#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""probe_cases（P0）：probe_audit 反例门 + 全库现状盘点报告。

不进 run_all 的部分：无。本文件注册为 run_all 第 31 项。
退出码 0=反例门全过（坏 probe 全被抓、好 probe 零违规）；1=有失败。

门的内容（开工单 P0 出口 + 主管 2026-11-01 复验追加）：
  * 5 条人造坏 §2 probe——空 source / 无 handcheck / kind=op_regression /
    handcheck 无算式 / expected 全字符串——必须全部被标记
    （对应 §2 P1 / P2 / P4 + 对抗集两处漏报的修复）；
  * 1 条合法 §2 probe（手算算式 + 教材引用 + 实跑对账）必须零违规、P6 通过——
    防止"见谁灭谁"的审计器；
  * 全库现状盘点：389 条 probe 按 §2 判据的分类计数与逐课分布（如实报，不美化，
    P1+ 批按此清单迁移；分组 = 实质缺陷随课修 / 格式迁移债冻结至迁移批）。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, os.path.join(PLUGIN, "tools"))

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

from probe_audit import audit_all, audit_probe, load_knowledge, load_registry, print_report, run_p6  # noqa: E402

_results = []


def check(name, cond, note=""):
    _results.append((name, bool(cond), note))
    print("    %s  %s%s" % ("PASS" if cond else "FAIL", name,
                            ("  — " + str(note) if note and not cond else "")))


# 合法 §2 probe（对照组）：手算 v2 = 10·R2/(R1+R2) = 10·1000/2000 = 5 V
GOOD = {
    "id": "circuit.p.ch02.good01", "course": "circuit",
    "point": "circuit.base.ch02.s01e01", "kind": "textbook_example",
    "source": {"textbook": "邱关源", "chapter": "第1章", "page": 30,
               "note": "分压例题改编：10V 均分"},
    "spec": {"op": "mna", "ground": "0", "elements": [
        {"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 10},
        {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": 1000},
        {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": 1000}]},
    "expected": {"2": 5}, "tolerance": 1e-9,
    "handcheck": "v2 = 10·R2/(R1+R2) = 10·1000/2000 = 5 V",
    "evidence": "data.voltages",
    "cap": "分压器中点电压 5 V（§2 格式对照样例）",
}

registry = load_registry()
knowledge = load_knowledge()

print("[反例门] §2 判据：3 条人造坏 probe 必须全被抓，1 条合法 probe 必须零违规")

bad1 = dict(GOOD, id="bad.empty_source", source="")
codes1 = {code for code, _ in audit_probe(bad1, registry, knowledge)}
check("坏1 空 source → P1 标记", "S_SOURCE_EMPTY" in codes1, sorted(codes1))

bad2 = dict(GOOD)
bad2.pop("handcheck")
bad2["id"] = "bad.no_handcheck"
codes2 = {code for code, _ in audit_probe(bad2, registry, knowledge)}
check("坏2 无 handcheck → P2 标记", "F_MISS_HANDCHECK" in codes2, sorted(codes2))

bad3 = dict(GOOD, id="bad.kind_regression", kind="op_regression")
codes3 = {code for code, _ in audit_probe(bad3, registry, knowledge)}
check("坏3 kind=op_regression → P4/回归类标记",
      "F_KIND_NOT_IN_WHITELIST" in codes3 and "S_REGRESSION_CLASS" in codes3, sorted(codes3))

# 主管 2026-11-01 对抗集必修：handcheck 无算式 / §2 expected 全字符串
bad4 = dict(GOOD, id="bad.handcheck_no_expr", handcheck="分压结果是 5V，没问题")
codes4 = {code for code, _ in audit_probe(bad4, registry, knowledge)}
check("坏4 handcheck 无算式（有数字没 =）→ S_HANDCHECK_NO_EXPR",
      "S_HANDCHECK_NO_EXPR" in codes4, sorted(codes4))

bad5 = dict(GOOD, id="bad.expected_all_strings", expected={"2": "5"})
codes5 = {code for code, _ in audit_probe(bad5, registry, knowledge)}
check("坏5 expected 全字符串（无数值锚点）→ S_NO_NUMERIC_ASSERT",
      "S_NO_NUMERIC_ASSERT" in codes5, sorted(codes5))

codes_good = audit_probe(dict(GOOD), registry, knowledge)
check("好 probe → 零违规", codes_good == [], codes_good)
status_good, detail_good = run_p6(GOOD)
check("好 probe → P6 实跑通过（mna v2=5V）", status_good == "pass", detail_good)

print("[现状盘点] 389 条存量 probe 按 §2 判据（只读，不改条目）")
result = audit_all()
print_report(result)

bad = [item for item in _results if not item[1]]
print("=" * 78)
print("probe_cases：共 %d 项检查，失败 %d 项（现状盘点结果见上，违规清单用 "
      "--json 自 probe_audit.py 取）" % (len(_results), len(bad)))
sys.exit(1 if bad else 0)
