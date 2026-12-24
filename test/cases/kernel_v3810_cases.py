#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.10 跨内核独立复检：温度单位、有载 Q、电荷分享、参数白名单与四门基础锚点。"""
import json, math, os, subprocess, sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:85]))


def close(a, b, rel=1e-7, abs_=1e-12):
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))


def run(kernel, spec):
    p = subprocess.run([sys.executable, os.path.join(SCRIPTS, kernel + ".py"),
                        "--spec-json", json.dumps(spec, ensure_ascii=False)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in p.stdout.strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 非单 JSON"}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def good(name, kernel, spec, allow_warn=True):
    out = run(kernel, spec)
    if not out.get("ok"):
        check(name, False, out.get("error", "err"))
        return None
    bad = [c["name"] for c in out.get("checks", []) if not c.get("pass")]
    if bad:
        check(name, False, "check 失败: %s" % bad[:2])
        return None
    if (not allow_warn) and out.get("warnings"):
        check(name, False, "意外告警: %s" % out["warnings"][0][:70])
        return None
    return out


# ---- 本轮修复项 ----
o = good("analog: ΔVth 越界只告警不再崩溃", "analog",
         {"op": "diff_amp_cmrr", "iss": 1e-4, "kn": 1e-4, "wl": 10,
          "lambda": 0.1, "ro_tail": 100000, "delta_vth": 0.1})
if o:
    check("analog: 告警含 5%% 原文", any("5% 精度" in w for w in o.get("warnings", [])))

o = good("hf: 外接负载降低有载 Q/BW 加倍", "hf",
         {"op": "lc_resonant_amp", "l_h": 1e-5, "c_f": 1e-10, "r_s": 5,
          "gm_s": 0.01, "load_rp": 20000})
if o:
    x = o["data"]
    w0 = 2 * math.pi * x["f0_hz"]
    ql = x["r_eff_ohm"] / (w0 * 1e-5)
    check("Q0=ω0L/r=63.2456", close(x["q_unloaded"], 63.24555320336759), x["q_unloaded"])
    check("Q_loaded=R_eff/(ω0L)=31.6228", close(x["q_loaded"], ql, rel=1e-9), x["q_loaded"])
    check("BW=f0/Q_loaded=159.155 kHz", close(x["bw_hz"], 159154.94309189531), x["bw_hz"])
    check("失谐 ξ 用有载 Q", close(x["xi"], ql * ((x["f0_hz"] + x["detune_hz"]) / x["f0_hz"] - x["f0_hz"] / (x["f0_hz"] + x["detune_hz"])), rel=1e-9), x["xi"])

o = good("semi: CVD t_c=700°C 按 973.15 K 算", "semi",
         {"op": "cvd", "t_c": 700, "r0_nm_min": 50, "ea_ev": 1.0})
if o:
    exp = 50 * math.exp(-1.0 / (8.617333262e-5 * 973.15))
    check("CVD rate=50·exp(−1/kT)=3.3124e-4", close(o["data"]["rate_nm_min"], exp, rel=2e-4), o["data"]["rate_nm_min"])

o = good("semi: thermal_budget 按摄氏转 K", "semi",
         {"op": "thermal_budget", "steps": [{"t_c": 1000, "t_min": 30},
                                              {"t_c": 900, "t_min": 60}],
          "d0_cm2_s": 1e-14, "ea_ev": 3.46})
if o:
    k = 8.617333262e-5
    dt = 1e-14 * math.exp(-3.46 / (k * 1273.15)) * 30 * 60 + 1e-14 * math.exp(-3.46 / (k * 1173.15)) * 60 * 60
    check("ΣDt 独立式（1000°C/30m+900°C/60m）", close(o["data"]["total_dt_cm2"], dt, rel=1e-9), o["data"]["total_dt_cm2"])
    check("diffusion_length_um=2√ΣDt·1e4", close(o["data"]["diffusion_length_um"], 2 * math.sqrt(dt) * 1e4, rel=1e-9), o["data"]["diffusion_length_um"])

o = good("process: cmos_flow 与 thermal_budget 交叉仍一致", "process", {"op": "cmos_flow", "variant": "nwell"})
if o:
    check("cmos_flow 无失败 check", all(c["pass"] for c in o["checks"]))

o = good("process: epitaxy t_diff_c 被白名单接受", "process",
         {"op": "epitaxy", "rate_um_min": 1, "t_min": 10, "n_s": 1e19,
          "n_epi": 1e15, "d0_cm2_s": 1, "ea_diff_ev": 3.0, "t_diff_c": 900, "t_diff_min": 10})
if o:
    check("不再告警未知参数 t_diff_c", not any("未知参数" in w for w in o.get("warnings", [])), o.get("warnings", [])[:1])
    xtr = o["data"]["x_tr_um"] * 1e-4
    x = xtr / (2 * math.sqrt(o["data"]["d_cm2_s"] * 10 * 60.0))
    check("x_tr 满足 erfc(x/2√Dt)=N_epi/N_s", close(math.erfc(x), 1e15 / 1e19, rel=1e-8), math.erfc(x))

o = good("mcu: spi_mode bit_order 被白名单接受", "mcu",
         {"op": "spi_mode", "cpol": 0, "cpha": 0, "bit_order": "lsb"})
if o:
    check("bit_order=LSB 且无未知参数告警", o["data"]["bit_order"] == "LSB" and not any("未知参数" in w for w in o.get("warnings", [])), o.get("warnings"))

o = good("mcu: memory_map 向量交叉标为 IRQ0(WWDG)", "mcu",
         {"op": "memory_map", "addr": 134217728})
if o:
    check("交叉 check 名为 IRQ0(WWDG)", any("IRQ0(WWDG)" in c["name"] for c in o["checks"]))

o = good("ic: tg_dynamic 电荷分享 V=(C1VDD+C2V2)/(C1+C2)", "ic",
         {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4,
          "c_node_f": 50e-15, "c_other_f": 50e-15, "v_other_v": 0})
if o:
    check("C1=C2=50fF、V2=0 → V_share=0.9V", close(o["data"]["v_share_v"], 0.9), o["data"]["v_share_v"])
    check("电荷分享回代 check 存在", any("电荷分享回代" in c["name"] for c in o["checks"]))

o = good("ic: tg_dynamic 只给 c_other 缺 v_other 报错", "ic",
         {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4,
          "c_node_f": 50e-15, "c_other_f": 50e-15}) if False else run("ic",
         {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4,
          "c_node_f": 50e-15, "c_other_f": 50e-15})
check("缺 v_other_v 报可读错误", (not o.get("ok")) and "v_other_v" in o.get("error", ""), o.get("error"))

# ---- 其他内核基础锚点（未发现回归） ----
o = good("ee: 12V 分压 1k/2k → 8V", "ee",
         {"op": "dc", "ground": "0", "elements": [
             {"name": "V1", "nodes": ["1", "0"], "type": "V", "value": 12},
             {"name": "R1", "nodes": ["1", "2"], "type": "R", "value": 1000},
             {"name": "R2", "nodes": ["2", "0"], "type": "R", "value": 2000}]})
if o:
    check("V(2)=8V", close(o["data"]["voltages"]["2"], 8.0), o["data"]["voltages"]["2"])

o = good("signal: 卷积 [1,2,3]*[0,1,0.5]", "signal",
         {"op": "convolution", "x": [1, 2, 3], "h": [0, 1, 0.5]})
if o:
    check("y=[0,1,2.5,4,1.5]", all(close(a, b) for a, b in zip(o["data"]["y"], [0, 1, 2.5, 4, 1.5])), o["data"]["y"])

o = good("signal: 3kHz@4kHz 折叠到 1kHz", "signal", {"op": "sampling", "freqs": [3000], "fs": 4000})
if o:
    check("folded_hz=[1000]", close(o["data"]["folded_hz"][0], 1000.0), o["data"]["folded_hz"])

o = good("digital: minterms(1,2) 真值表 XOR", "digital", {"op": "truth_table", "vars": ["A", "B"], "minterms": [1, 2]})
if o:
    check("out=[0,1,1,0]", [r["out"] for r in o["data"]["truth_table"]] == [0, 1, 1, 0], [r["out"] for r in o["data"]["truth_table"]])

o = good("digital: 12bit/2.5V ADC LSB+SQNR", "digital",
         {"op": "adc_dac", "n_bits": 12, "vref": 2.5, "arch": "sar",
          "f_clk": 1e7, "fs_hz": 8e5, "fin_hz": 2e5})
if o:
    check("LSB=2.5/4096=0.61035mV", close(o["data"]["lsb_v"], 2.5 / 4096), o["data"]["lsb_v"])
    check("SQNR=74.0 dB", close(o["data"]["sqnr_db"], 74.0), o["data"]["sqnr_db"])

o = good("comm: 等概四符号熵=2 bit", "comm", {"op": "entropy", "probs": [0.25, 0.25, 0.25, 0.25]})
if o:
    check("H=2 bit", close(o["data"]["h_bit"], 2.0), o["data"]["h_bit"])

o = good("dsp: 循环卷积 N=6 等于线性卷积", "dsp",
         {"op": "circular_conv", "x": [1, 2, 3, 4], "h": [1, 1, 1], "n_out": 6})
if o:
    check("y=[1,3,6,9,7,4]", all(close(a, b) for a, b in zip(o["data"]["y_circ"], [1, 3, 6, 9, 7, 4])), o["data"]["y_circ"])

print("\nCHECKS=%d FAILED=%d" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
