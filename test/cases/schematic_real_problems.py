
        #!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Z1.5-B：三道教材真题（不许从 golden 集改参数——网表从题干文字自己写）。

P1 分压偏置共射：V_CC=12 V，R_C=3.3 kΩ，R_E=1 kΩ，R1=47 kΩ，R2=10 kΩ，β=100，
   C1/C2 耦合，R_L=10 kΩ。
P2 单相桥式整流+电容滤波+负载：u₂=20 V（有效值），四只理想二极管，C=1000 µF，
   R_L=100 Ω。
P3 两级阻容耦合共射：每级 R_C=3 kΩ、R_E=1 kΩ、分压 R1=47 kΩ/R2=10 kΩ，级间耦合
   电容 10 µF，末级带 R_L=5.1 kΩ（元件总数应 ≥14）。

每题四样交付：题干原文（PROBLEMS 里）+ spec JSON（报 report）+ 渲染 PNG + 人眼
自评（写在 report 的 observations；规矩：写实际观察，禁止"通过/正常/OK"）。
门：oracle / geom 五条 / size（复用 schematic_dirty_cases 的门序列，判据零新增）。
数值与图同源：netlist 的 value 字符串与 ee 分析用的数值来自同一份 VALUES 常量
（e2e_schematic_problem.py 做程序化比对）。
"""
import json
import os
import sys
import tempfile

if sys.stdout is not None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, os.pardir, os.pardir))
OUT_DIR = os.path.join(ROOT, "test", "out", "real-problems")
REPORT = os.path.join(OUT_DIR, "real-problems-report.json")
sys.path.insert(0, HERE)

# ---- 数值唯一事实源：图与 ee 分析都从这里取（Z1.5-C 自检口径）----
VALUES = {
    "P1": {"vcc": 12.0, "r1": "47k", "r2": "10k", "rc": "3.3k", "re": "1k",
           "beta": 100, "c1": "10u", "c2": "10u", "rl": "10k"},
    "P2": {"u2_rms": 20.0, "c": "1000u", "rl": "100", "f_mains": 50},
    "P3": {"vcc": 12.0, "r11": "47k", "r12": "10k", "rc1": "3k", "re1": "1k",
           "r21": "47k", "r22": "10k", "rc2": "3k", "re2": "1k",
           "cin": "10u", "c12": "10u", "cout": "10u", "rl": "5.1k", "beta": 100},
}


def _el(etype, name, nodes, value):
    return {"type": etype, "name": name, "nodes": nodes, "value": value}


def build_specs():
    v1, v2, v3 = VALUES["P1"], VALUES["P2"], VALUES["P3"]
    p1 = {
        "statement": "分压偏置共射放大电路：V_CC=12 V，R_C=3.3 kΩ，R_E=1 kΩ，"
                     "R1=47 kΩ，R2=10 kΩ，β=100，C1/C2 为耦合电容，R_L=10 kΩ。"
                     "画标准原理图（含输入/输出端口）。",
        "values": v1,
        "spec": {
            "open_ports": True,
            "port_names": {"5": "Vin", "6": "Vout"},
            "netlist": [
                _el("V", "VCC", ["1", "0"], v1["vcc"]),
                _el("R", "R1", ["1", "2"], v1["r1"]),
                _el("R", "R2", ["2", "0"], v1["r2"]),
                _el("R", "RC", ["1", "3"], v1["rc"]),
                _el("R", "RE", ["4", "0"], v1["re"]),
                {"type": "Q", "name": "Q1", "nodes": ["3", "2", "4"], "polarity": "npn"},
                _el("C", "C1", ["5", "2"], v1["c1"]),
                _el("C", "C2", ["3", "6"], v1["c2"]),
                _el("R", "RL", ["6", "0"], v1["rl"]),
            ],
        },
    }
    p2 = {
        "statement": "单相桥式整流 + 电容滤波 + 负载：变压器二次电压 u₂=20 V（有效值），"
                     "四只理想二极管接成单相桥式整流，滤波电容 C=1000 µF 与负载 "
                     "R_L=100 Ω 并联。画标准原理图。",
        "values": v2,
        "spec": {
            "netlist": [
                _el("VAC", "U2", ["a", "b"], v2["u2_rms"]),
                _el("D", "D1", ["a", "p"], None),
                _el("D", "D2", ["b", "p"], None),
                _el("D", "D3", ["n", "a"], None),
                _el("D", "D4", ["n", "b"], None),
                _el("C", "C1", ["p", "n"], v2["c"]),
                _el("R", "RL", ["p", "n"], v2["rl"]),
            ],
        },
    }
    p3 = {
        "statement": "两级阻容耦合共射放大电路：每级 R_C=3 kΩ、R_E=1 kΩ、分压 "
                     "R1=47 kΩ/R2=10 kΩ，级间耦合电容 10 µF，末级带负载 "
                     "R_L=5.1 kΩ（元件总数应 ≥14）。画标准原理图。",
        "values": v3,
        "spec": {
            "open_ports": True,
            # v1.7.4：Cout 的 10µF 与 Vout 端口标签在 0.28 默认档互叠
            # （geom 门 label_overlap 红）；0.08–0.14 档三维全净，取 0.10。
            "label_gap": 0.10,
            "port_names": {"5": "Vin", "10": "Vout"},
            "netlist": [
                _el("V", "VCC", ["1", "0"], v3["vcc"]),
                _el("R", "R11", ["1", "2"], v3["r11"]),
                _el("R", "R12", ["2", "0"], v3["r12"]),
                _el("R", "RC1", ["1", "3"], v3["rc1"]),
                _el("R", "RE1", ["4", "0"], v3["re1"]),
                {"type": "Q", "name": "Q1", "nodes": ["3", "2", "4"], "polarity": "npn"},
                _el("C", "Cin", ["5", "2"], v3["cin"]),
                _el("C", "C12", ["3", "6"], v3["c12"]),
                _el("R", "R21", ["1", "7"], v3["r21"]),
                _el("R", "R22", ["7", "0"], v3["r22"]),
                _el("R", "RC2", ["1", "8"], v3["rc2"]),
                _el("R", "RE2", ["9", "0"], v3["re2"]),
                {"type": "Q", "name": "Q2", "nodes": ["8", "7", "9"], "polarity": "npn"},
                _el("C", "Cout", ["8", "10"], v3["cout"]),
                _el("R", "RL", ["10", "0"], v3["rl"]),
            ],
        },
    }
    return [("P1_divider_ce", p1), ("P2_bridge_rectifier", p2), ("P3_two_stage_ce", p3)]

def _run_problem(pid, problem, _cli, _env, _gates_for, _rm_stale):
    """单道真题：出图 + oracle/geom/size 三门。返回（row, local_failures）。"""
    local = []
    row = {"id": pid, "statement": problem["statement"]}
    spec = json.loads(json.dumps(problem["spec"]))
    spec["backend"] = "auto"
    png = os.path.join(OUT_DIR, "%s.png" % pid)
    _rm_stale(png)
    spec["out"] = png
    result = _cli(spec, env=_env())
    row["ok"] = result.get("ok")
    row["backend"] = result.get("backend")
    row["page_cm"] = result.get("page_cm")
    row["cell_cm"] = result.get("cell_cm")
    row["png"] = os.path.isfile(png)
    row["fallback"] = result.get("backend_fallback")
    row["warnings"] = (result.get("warnings") or [])[:4]
    if not result.get("ok"):
        local.append("%s 出图失败：%s / %s" % (pid, result.get("error_code"),
                                              (result.get("error") or "")[:120]))
        return row, local
    if not os.path.isfile(png):
        local.append("%s ok=true 但 PNG 不存在" % pid)
        return row, local
    _gates_for(spec, result, local, row)
    # 元件数（P3 应 ≥14）
    row["n_elements"] = len(problem["spec"]["netlist"])
    if pid == "P3_two_stage_ce" and row["n_elements"] < 14:
        local.append("P3 元件数 %d < 14" % row["n_elements"])
    print("%-22s ok=%s backend=%-12s page=%s cell=%s 元件=%d"
          % (pid, result.get("ok"), result.get("backend"), row["page_cm"],
             row["cell_cm"], row["n_elements"]))
    return row, local


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    from schematic_dirty_cases import _cli, _env, _gates_for, _rm_stale
    failures = []
    rows = []
    # v1.7.3 T3：三道真题互相独立（产物 <pid>.png，编译标签 pid 不同），
    # 3 并发执行；报告 rows/failures 仍按 build_specs 原序。
    from concurrent.futures import ThreadPoolExecutor
    specs = build_specs()
    with ThreadPoolExecutor(max_workers=3) as pool:
        out = list(pool.map(lambda it: _run_problem(it[0], it[1], _cli, _env,
                                                   _gates_for, _rm_stale), specs))
    for row, local in out:
        rows.append(row)
        failures.extend(local)
    # 人眼自评占位：observations 由渲染者检视 PNG 后写进 report（不许写"通过"）
    observations = json.load(open(os.path.join(HERE, "real_problem_observations.json"),
                                  encoding="utf-8")) if os.path.isfile(
        os.path.join(HERE, "real_problem_observations.json")) else {}
    for row in rows:
        row["observations"] = observations.get(row["id"], "（待检视 PNG 后填写）")
    report = {"rows": rows, "failures": failures,
              "verdict": "PASS" if not failures else "FAIL"}
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=OUT_DIR)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)
    os.replace(tmp, REPORT)
    print("=" * 76)
    print("报告：%s" % REPORT)
    if failures:
        print("FAIL %d 项：" % len(failures))
        for item in failures:
            print("  -", item)
        return 1
    print("ALL PASS：3 道真题出图 + oracle/geom/size 全门绿")
    return 0


if __name__ == "__main__":
    sys.exit(main())
