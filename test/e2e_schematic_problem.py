#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1.5-C：做题通道端到端（一条命令跑完三道真题的完整链路）。

  题目文字 → ① mech_read_problem（读题）
           → ② mech_analyze（ee 内核 op：静态工作点 / 输出幅度）
           → ③ viz_schematic（backend=auto 出电路图）
           → ④ mech_card（题解卡，图必须嵌进卡：figures 字段）
           → ⑤ 自检（图上元件值与分析参数同一份 VALUES——数值与图同源）

四条硬要求（任务书 Z1.5-C）：
  1. 卡片 JSON 里能读到指向电路图 PNG 的路径（新增 figures 字段，不覆盖原题图），
     save→get 往返后路径仍在且文件存在（走 lib/cards.js 本体，不是测试复制品）；
  2. 数值与图同源：netlist 的 value 与 ee 分析参数都从 test/cases/
     schematic_real_problems.VALUES 解析（同一次 _parse_value），程序化比对；
  3. 覆盖率单列：读题/分析/出图/出卡 各自 PASS/SKIP，SKIP 不并入通过率；
  4. 失败指到环节：哪个 op、什么 error、哪个文件。

交付：e2e-schematic-problem.log + 3 张卡（含图）+ 3 段 JSON + 四环节覆盖率表。
跑法：python test/e2e_schematic_problem.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir))   # 本文件在 test/ 下，repo 根 = 上一级
WORKSPACE = os.path.join(ROOT, "test", "out", "e2e-cards")
LOG = os.path.join(WORKSPACE, "e2e-schematic-problem.log")
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "cases"))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

import schematic_real_problems as problems  # noqa: E402

STAGES = ("读题", "分析", "出图", "出卡")


def _log(msg):
    print(msg)


def _head_line():
    head = "?"
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True).stdout.strip()
    except Exception:
        pass
    import time
    return "HEAD=%s 时间=%s" % (head, time.strftime("%Y-%m-%d %H:%M:%S"))


def _run_kernel(script, payload, timeout=600):
    """跑 scripts/<script> 内核（stdout 恰一个 JSON；子进程契约与 e2e_cases 同款）。

    PYTHONPATH 必须**合并**而非覆盖：.pylibs 在前（纯 Python vendor），
    外层已配好的依赖 site-packages 原样保留——覆盖会让子进程丢 numpy/
    matplotlib，出图环节直接 traceback（v1.7.3 T3 实测本机红项根因）。
    """
    _pypath = os.pathsep.join(p for p in (
        os.path.join(ROOT, ".pylibs"), os.environ.get("PYTHONPATH", "")) if p)
    proc = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", script),
         "--spec-json", json.dumps(payload, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=dict(os.environ, PYTHONIOENCODING="utf-8",
                                  PYTHONPATH=_pypath))
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "error": "stdout 非法 JSON（%s）：%r"
                % (script, (proc.stdout or proc.stderr)[:200])}


def _si(value_str):
    """走产品自己的 SI 解析（数值与图同源的唯一出口）。"""
    import schematic_v2 as v2
    return float(v2._parse_value(value_str, "e2e"))

def analyze_problem(pid, values):
    """② 分析环节：ee 内核真跑 + 手算互检（参数全部来自 VALUES）。"""
    if pid == "P2_bridge_rectifier":
        rl = _si(values["rl"])
        i_load = round(1.4 * values["u2_rms"] / rl, 3)   # 一阶估算 Vdc/RL 传给内核
        payload = {"op": "rectifier", "type": "full",
                   "v_rms": values["u2_rms"], "f_mains": values["f_mains"],
                   "c": _si(values["c"]), "i_load": i_load}
        out = _run_kernel("ee.py", payload)
        if not out.get("ok"):
            return None, out, payload
        v_pk = (out.get("data") or {}).get("v_pk_out")
        hand = values["u2_rms"] * 2 ** 0.5 - 2 * 0.7
        ok = v_pk is not None and abs(v_pk - hand) < 0.2
        return ok, out, payload
    if pid == "P3_two_stage_ce":
        stages = []
        ok_all = True
        for suffix, rc_key, re_key in (("1", "rc1", "re1"), ("2", "rc2", "re2")):
            payload = {"op": "bjt", "kind": "npn", "config": "divider",
                       "vcc": values["vcc"], "beta": values["beta"],
                       "r1": _si(values["r11" if suffix == "1" else "r21"]),
                       "r2": _si(values["r12" if suffix == "1" else "r22"]),
                       "rc": _si(values[rc_key]), "re": _si(values[re_key])}
            out = _run_kernel("ee.py", payload)
            hand_ic = (values["vcc"] * _si(values["r12" if suffix == "1" else "r22"])
                       / (_si(values["r11" if suffix == "1" else "r21"])
                          + _si(values["r12" if suffix == "1" else "r22"])) - 0.7) \
                / _si(values[re_key]) * 1e3  # mA
            ic = None
            data = out.get("data") or {}
            for key in ("ic_a", "i_c", "ic"):
                if key in data:
                    ic = data[key]
                    break
            ok = out.get("ok") and ic is not None \
                and abs(float(ic) * 1e3 - hand_ic) / abs(hand_ic) < 0.15
            ok_all = ok_all and ok
            stages.append({"stage": suffix, "payload": payload, "result": out,
                           "hand_ic_mA": round(hand_ic, 4), "consistent": ok})
        return ok_all, {"stages": stages}, None
    payload = {"op": "bjt", "kind": "npn", "config": "divider",
               "vcc": values["vcc"], "beta": values["beta"],
               "r1": _si(values["r1"]), "r2": _si(values["r2"]),
               "rc": _si(values["rc"]), "re": _si(values["re"])}
    out = _run_kernel("ee.py", payload)
    data = out.get("data") or {}
    ic = None
    for key in ("ic_a", "i_c", "ic"):
        if key in data:
            ic = data[key]
            break
    hand_ic = (values["vcc"] * _si(values["r2"]) / (_si(values["r1"]) + _si(values["r2"]))
               - 0.7) / _si(values["re"]) * 1e3
    ok = out.get("ok") and ic is not None \
        and abs(float(ic) * 1e3 - hand_ic) / abs(hand_ic) < 0.15
    return ok, out, payload


def _card_roundtrip(payload):
    """④ 出卡：node 走 lib/cards.js 本体 save→get 往返。"""
    node = shutil.which("node") or shutil.which("node.exe")
    if not node:
        return {"ok": False, "error": "PATH 上没有 node"}
    helper = os.path.join(HERE, "e2e_card_roundtrip.mjs")
    proc = subprocess.run(
        [node, helper, WORKSPACE, json.dumps(payload, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=60)
    try:
        return json.loads(proc.stdout)
    except Exception:
        return {"ok": False, "error": "card 往返输出非法：%r" % (proc.stderr or proc.stdout)[:300]}


def main():
    os.makedirs(WORKSPACE, exist_ok=True)
    failures = []
    table = []
    cards = {}
    for pid, problem in problems.build_specs():
        values = problem["values"]
        spec = json.loads(json.dumps(problem["spec"]))
        row = {"id": pid, "stages": {}}
        _log("=== %s ===" % pid)
        # ① 读题：纯文字题干、无题图 → 如实 SKIP（不并入通过率）
        row["stages"]["读题"] = {"status": "SKIP",
                                 "note": "纯文字题干（无题图可读）；转写=题干原文入卡"}
        # ② 分析
        try:
            ok, result, payload = analyze_problem(pid, values)
        except Exception as exc:
            ok, result, payload = False, {"error": "%s: %s" % (type(exc).__name__, exc)}, None
        row["stages"]["分析"] = {"status": "PASS" if ok else "FAIL",
                                 "op": "ee.py op=rectifier" if pid.startswith("P2") else "ee.py op=bjt",
                                 "error": None if ok else str(result)[:220]}
        if not ok:
            failures.append("%s 环节=分析 op=%s error=%s"
                            % (pid, row["stages"]["分析"]["op"],
                               row["stages"]["分析"]["error"]))
        # ③ 出图
        png = os.path.join(WORKSPACE, "%s.png" % pid)
        if os.path.isfile(png):
            os.remove(png)
        spec["backend"] = "auto"
        spec["out"] = png
        rendered = _run_kernel("schematic.py", spec, timeout=900)
        ok3 = rendered.get("ok") and os.path.isfile(png)
        row["stages"]["出图"] = {"status": "PASS" if ok3 else "FAIL",
                                 "backend": rendered.get("backend"),
                                 "error": None if ok3 else str(rendered.get("error"))[:220]}
        if not ok3:
            failures.append("%s 环节=出图 error=%s" % (pid, rendered.get("error")))
        # ⑤ 自检（同源比对）：spec 的 value 字符串 ↔ VALUES ↔ ee 参数
        same_source = True
        detail = []
        name_value = {item["name"]: item.get("value")
                      for item in spec["netlist"] if item.get("name")}
        if pid == "P1_divider_ce":
            for name, key in (("R1", "r1"), ("R2", "r2"), ("RC", "rc"),
                              ("RE", "re"), ("C1", "c1"), ("C2", "c2"), ("RL", "rl")):
                if name_value.get(name) != values[key]:
                    same_source = False
                    detail.append("%s: 图=%r VALUES=%r" % (name, name_value.get(name), values[key]))
            same_source = same_source and name_value.get("VCC") == values["vcc"]
        elif pid == "P2_bridge_rectifier":
            same_source = (name_value.get("C1") == values["c"]
                           and name_value.get("RL") == values["rl"]
                           and name_value.get("U2") == values["u2_rms"])
        else:
            for name, key in (("R11", "r11"), ("R12", "r12"), ("RC1", "rc1"),
                              ("RE1", "re1"), ("R21", "r21"), ("R22", "r22"),
                              ("RC2", "rc2"), ("RE2", "re2"), ("Cin", "cin"),
                              ("C12", "c12"), ("Cout", "cout"), ("RL", "rl")):
                if name_value.get(name) != values[key]:
                    same_source = False
                    detail.append("%s: 图=%r VALUES=%r" % (name, name_value.get(name), values[key]))
            same_source = same_source and name_value.get("VCC") == values["vcc"]
        row["same_source"] = {"ok": same_source, "detail": detail[:4]}
        if not same_source:
            failures.append("%s 自检（数值与图同源）红：%s" % (pid, detail))
        # ④ 出卡（含图）
        card_payload = {
            "id": "e2e-" + pid.lower(),
            "title": problem["statement"][:40],
            "transcription": problem["statement"],
            "given": {k: v for k, v in values.items()},
            "figures": [png],
            "answers": {"analysis": result if isinstance(result, dict) else str(result)},
            "doubts": [],
        }
        card_out = _card_roundtrip(card_payload)
        ok4 = False
        if card_out.get("ok"):
            figs = card_out.get("roundtrip_figures") or []
            ok4 = bool(figs) and os.path.isfile(figs[0])
        row["stages"]["出卡"] = {"status": "PASS" if ok4 else "FAIL",
                                 "card_path": card_out.get("path"),
                                 "error": None if ok4 else str(card_out.get("error"))[:200]}
        if not ok4:
            failures.append("%s 环节=出卡 error=%s" % (pid, card_out.get("error")))
        cards[pid] = card_out.get("path")
        table.append(row)
        _log("  读题=SKIP(无题图)  分析=%s  出图=%s(%s)  出卡=%s  同源=%s"
             % (row["stages"]["分析"]["status"],
                row["stages"]["出图"]["status"], row["stages"]["出图"].get("backend"),
                row["stages"]["出卡"]["status"], same_source))

    # ---- 覆盖率表（SKIP 不并入通过率分母）----
    _log("")
    _log("四环节覆盖率表：")
    total = passed = skipped = 0
    for row in table:
        cells = []
        for stage in STAGES:
            st = row["stages"][stage]["status"]
            total += 1
            if st == "PASS":
                passed += 1
            elif st == "SKIP":
                skipped += 1
            cells.append("%s=%s" % (stage, st))
        _log("  %-20s %s" % (row["id"], "  ".join(cells)))
    rated = total - skipped
    _log("  计入通过率的环节 %d 个：PASS %d / FAIL %d（另有 SKIP %d 不计入分母）"
         % (rated, passed, rated - passed, skipped))
    _log("")
    report = {"head": _head_line(), "table": table, "cards": cards,
              "coverage": {"total": total, "pass": passed, "skip": skipped,
                           "rated": rated, "pass_in_rated": passed},
              "failures": failures,
              "verdict": "PASS" if not failures else "FAIL",
              "one_command_exit0": not failures}
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=WORKSPACE)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, os.path.join(WORKSPACE, "e2e-schematic-problem.json"))
    if failures:
        _log("FAIL %d 项：" % len(failures))
        for item in failures:
            _log("  - " + str(item))
        return 1
    _log("ALL PASS：一条命令 exit 0；3 张卡真带图（save→get 往返路径仍在且文件存在）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
