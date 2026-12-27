# -*- coding: utf-8 -*-
"""9 内核全面普查回归：独立解析复算的确定性缺陷（禁止照抄实现式作为期望）。"""
import json, os, subprocess, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
fails = []; n = 0
def run(k, spec):
    p = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", k + ".py"),
                        "--spec-json", json.dumps(spec, ensure_ascii=False)],
                       capture_output=True, text=True, encoding="utf-8")
    try: return json.loads(p.stdout)
    except Exception: return {"ok": False, "error": p.stdout + p.stderr}
def ck(name, cond, msg=""):
    global n; n += 1
    print(("PASS " if cond else "FAIL ") + name + ("  " + msg if msg else ""))
    if not cond: fails.append(name)

# signal
r = run("signal", {"op": "statespace", "tf": {"num": [1, 2], "den": [2, 4, 2]}})
d = r.get("data", {}); tf = d.get("tf", {}); num = tf.get("num"); den = tf.get("den")
ck("signal:statespace 分子同步除 den[0]", r.get("ok") and num == [0.0, 0.5, 1.0] and den == [1.0, 2.0, 1.0], str((num, den)))
r = run("signal", {"op": "sysresp", "num": [2, 2], "den": [1, 2, 2]})
ck("signal:sysresp 含零点不套二阶解析公式", r.get("ok") and all(c["pass"] for c in r.get("checks", [])), r.get("error", ""))
r = run("signal", {"op": "sys_interconnect", "H1": {"num": [1], "den": [1, -1]}, "H2": {"num": [1, -1], "den": [1, 2]}, "mode": "series"})
ck("signal:sys_interconnect 消去公共零极点后稳定", r.get("ok") and all(c["pass"] for c in r.get("checks", [])), json.dumps(r.get("data", {}), ensure_ascii=False)[:150])
# digital
r = run("digital", {"op": "kmap_minimize", "vars": ["a", "b", "c"], "minterms": [1, 2, 3, 4, 5, 6]})
d = r.get("data", {})
ck("digital:qmc 3变量精确最小覆盖=3项", r.get("ok") and d.get("sop", {}).get("n_terms") == 3, str(d.get("sop")))
# concept
r = run("concept", {"op": "claim_judge", "course": "analog", "claim": "温度升高二极管压降增大；小信号电阻与偏置电流成正比"})
ck("concept:复合子句双命中不崩溃", r.get("ok") and r.get("data", {}).get("verdict") is False, r.get("error", ""))
# mcu
r = run("mcu", {"op": "uart", "variant": "mcs51", "f_osc_hz": 11059200, "baud": 9600, "smod": 0})
ck("mcu:8051 UART TH1=0xFD(253)、9600Bd", r.get("ok") and r["data"]["th1_reload"] == 253 and abs(r["data"]["baud_actual"] - 9600) < 1e-9, r.get("error", ""))
r = run("mcu", {"op": "timer", "variant": "mcs51", "f_clk_hz": 12e6, "timer_mode": 1, "t_target_s": 0.05})
ck("mcu:8051 方式1 50ms@12MHz 初值=15536", r.get("ok") and r["data"]["counts"] == 15536 and abs(r["data"]["period_s"] - 0.05) < 1e-12, r.get("error", ""))
r = run("mcu", {"op": "adc_spec", "vref": 3.3, "n_bits": 12, "r_in_ohm": 1000, "c_hold_f": 10e-12})
expected = 13 * 0.6931471805599453 * 10e-9
ck("mcu:ADC 建立时间=(n+1)ln2·τ", r.get("ok") and abs(r["data"]["settling_s"] - expected) < 1e-18, r.get("error", ""))
r = run("mcu", {"op": "interrupt", "variant": "8051", "sources": [{"name": "int0", "priority": 0}, {"name": "timer0", "priority": 1}]})
ck("mcu:8051 优先级数值大者先响应", r.get("ok") and r["data"]["response_order"][0] == "timer0", r.get("error", ""))
r = run("mcu", {"op": "interrupt", "variant": "stc8h", "sources": [{"name": "int0", "priority": 0}, {"name": "int2", "priority": 3}, {"name": "uart1", "priority": 3}]})
ck("mcu:STC8H INT2 固定最低、同级按向量序", r.get("ok") and r["data"]["response_order"] == ["uart1", "int0", "int2"], r.get("error", ""))
r = run("mcu", {"op": "pwm_config", "f_clk_hz": 72e6, "prescaler": 100, "f_target_hz": 10000})
ck("mcu:PWM 非 2^n TOP 保留小数分辨率", r.get("ok") and r["data"]["top"] == 71 and abs(r["data"]["resolution_bits"] - __import__("math").log2(72)) < 1e-12, r.get("error", ""))
# ic
r = run("ic", {"op": "miller_comp", "gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12, "cl": 2e-12, "i_tail": 2e-5, "rz_ohm": 300})
ck("ic:miller 0<Rz<1/gm2 零点仍为 RHP", r.get("ok") and r["data"]["fz_rhp"] is True and r["data"]["fz_hz"] > 0, r.get("error", ""))
r = run("ic", {"op": "single_stage", "kind": "cascode", "kn": 1e-4, "wl": 10, "vov": 0.2, "lambda": 0.05, "eta": 0.2})
d = r.get("data", {})
ck("ic:cascode Rout 含体效应 (gm(1+η)ro1ro2)", r.get("ok") and abs(d["rout_ohm"] - (2 * d["ro_ohm"] + 1.2 * d["gm_s"] * d["ro_ohm"] ** 2)) < 1e-6, r.get("error", ""))
print("CHECKS=%d FAILED=%d" % (n, len(fails)))
sys.exit(1 if fails else 0)
