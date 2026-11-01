#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B4 专项自测（v1.4.0）：射频/高频/单片机的 14 个新 op。

裁决口径：本文件**不注册进 run_all**（保持 29 项出口口径不变），每批独立跑、单独交日志。
每个 op：≥1 条手算数值断言 + ≥1 条边界可读报错断言 + 1 条最小输入回归
（≥2 条 checks 且含指定交叉——B2 返单后的固定模式）；内核 checks 必须全绿。

跑法：python test/cases/b4_cases.py     （退出码 0=全过，1=有失败）
"""

import json
import math
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(HERE)), "scripts")

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-56s %s" % ("PASS" if ok else "FAIL", name, str(note)[:110]))


def run(kernel, spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([sys.executable, os.path.join(SCRIPTS, kernel + ".py"),
                           "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def run_ok(name, kernel, spec, verify=None, note=""):
    value = run(kernel, spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return value
    failed = [c for c in value.get("checks", []) if not c.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return value
    if verify is not None:
        try:
            verdict = verify(value.get("data") or {})
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return value
        if isinstance(verdict, tuple):
            good, vnote = verdict
        else:
            good, vnote = bool(verdict), ""
        if not good:
            check(name, False, vnote)
            return value
        note = vnote or note
    check(name, True, note)
    return value


def run_err(name, kernel, spec, expect):
    value = run(kernel, spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error,
          error[:110])


def has_cross(value, keyword, min_checks=2):
    """最小输入回归断言：checks ≥ min_checks 且含指定交叉名的通过项。"""
    checks = value.get("checks", [])
    return (value.get("ok") and len(checks) >= min_checks
            and any(keyword in c.get("name", "") and c.get("pass") for c in checks))


MU0 = 1.2566370614359173e-6

print("=" * 70)
print("B4 专项自测：射频（rf）5 op")
print("=" * 70)

# ---- rf:lna_nfmatch -------------------------------------------------------
_F_EXP = 10 ** 0.05 + (4 * 10 / 50) * 0.09 / ((1 - 0.04) * 1.5 ** 2)
_v = run_ok("lna_nfmatch：Γs=0.2∠0 → NF=0.6271dB（手算 F=1.15535）",
            "rf", {"op": "lna_nfmatch", "nfmin_db": 0.5, "gamma_opt_mag": 0.5,
                   "gamma_opt_deg": 0, "rn_ohm": 10, "gamma_s_mag": 0.2, "gamma_s_deg": 0},
            lambda d: abs(d["nf_db"] - 10 * math.log10(_F_EXP)) < 1e-9
            and abs(d["f_linear"] - _F_EXP) < 1e-12,
            "F=Fmin+0.8·0.09/2.16")
check("  └ 最小输入回归：≥3 checks（Γopt 锚点+两路径+dB 回代）",
      has_cross(_v, "两路径", min_checks=3))
run_err("lna_nfmatch：Γs=1.2", "rf",
        {"op": "lna_nfmatch", "nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 0,
         "rn_ohm": 10, "gamma_s_mag": 1.2}, "应在 [0,1)")

# ---- rf:iip3 --------------------------------------------------------------
_v = run_ok("iip3：双音 −10/−5/−25 → IIP3=0 dBm",
            "rf", {"op": "iip3", "p_in_dbm": -10, "p_fund_dbm": -5, "p_im3_dbm": -25,
                   "p1db_dbm": -10},
            lambda d: abs(d["iip3_dbm"]) < 1e-12
            and abs(d["iip3_from_p1db_dbm"] + 0.4) < 1e-9,
            "IIP3=P_in+ΔP/2；P1dB+9.6 与 rf:mixer 同约定")
check("  └ 最小输入回归：双音两路径 + rf:mixer 交叉",
      has_cross(_v, "两路径", min_checks=2))
_v = run_ok("iip3：级联 [(10,0),(10,20)] → −0.4139 dBm",
            "rf", {"op": "iip3", "stages": [{"gain_db": 10, "iip3_dbm": 0},
                                            {"gain_db": 10, "iip3_dbm": 20}]},
            lambda d: abs(d["iip3_total_dbm"] - 10 * math.log10(1 / 1.1)) < 1e-9,
            "1/IIP3=1/1+10/100 → 1/1.1 mW")
run_err("iip3：ΔP≤0", "rf",
        {"op": "iip3", "p_in_dbm": -10, "p_fund_dbm": -25, "p_im3_dbm": -5}, "应 >0")

# ---- rf:vco_tuning --------------------------------------------------------
_L, _CJ0, _M, _PHI = 1e-7, 2e-11, 0.5, 0.9


def _fv(v):
    return 1.0 / (2 * math.pi * math.sqrt(_L * _CJ0 * (1 + v / _PHI) ** (-_M)))


_v = run_ok("vco_tuning：C(V) 120.9→162.4 MHz、Kvco 解析=数值",
            "rf", {"op": "vco_tuning", "l_h": _L, "cj0_f": _CJ0, "m": _M, "phi_v": _PHI,
                   "v_min": 0.3, "v_max": 3.0, "q": 10},
            lambda d: abs(d["f_min_hz"] - _fv(0.3)) < 1e-3
            and abs(d["f_max_hz"] - _fv(3.0)) < 1e-3
            and abs(d["kvco_avg_hz_v"] - (_fv(3.0) - _fv(0.3)) / 2.7) < 1e-3,
            "f(V)=1/(2π√(L·Cj0(1+V/φ)^(−m)))")
check("  └ 最小输入回归：Kvco 双路径 + rf:resonator 交叉",
      has_cross(_v, "与 rf:resonator op 交叉", min_checks=3))
run_err("vco_tuning：m=0", "rf",
        {"op": "vco_tuning", "l_h": _L, "cj0_f": _CJ0, "m": 0, "phi_v": 0.9,
         "v_min": 0.3, "v_max": 3.0}, ">0")

# ---- rf:pa_loadline -------------------------------------------------------
_v = run_ok("pa_loadline：乙类 12V/1A/180° → 3W、η=π/4、R_opt=24Ω",
            "rf", {"op": "pa_loadline", "vcc": 12, "i_max": 1.0, "conduction_angle_deg": 180},
            lambda d: abs(d["p_out_w"] - 3.0) < 1e-12
            and abs(d["eta"] - math.pi / 4) < 1e-12
            and abs(d["r_opt_ohm"] - 24.0) < 1e-9,
            "I_dc=1/π、I_1=0.5（余弦脉冲 θc=90°）")
check("  └ 最小输入回归：数值积分 + ee:ac_power_complex 交叉",
      has_cross(_v, "与 ee:ac_power_complex op 交叉", min_checks=3))
run_err("pa_loadline：导通角 400°", "rf",
        {"op": "pa_loadline", "vcc": 12, "i_max": 1.0, "conduction_angle_deg": 400},
        "(0, 360]")

# ---- rf:onchip_inductor ---------------------------------------------------
_din = 200 - 2 * (6 * 5 + 5 * 2)
_davg = (200 + _din) / 2 * 1e-6
_rhof = (200 - _din) / (200 + _din)
_L_EXP = (MU0 * 36 * _davg * 0.45) * (math.log(2.07 / _rhof) + 0.18 * _rhof)
_v = run_ok("onchip_inductor：n=6/w=5/s=2/d_out=200 → L≈7.032nH",
            "rf", {"op": "onchip_inductor", "n_turns": 6, "w_um": 5, "s_um": 2,
                   "d_out_um": 200, "freq_hz": 1e9},
            lambda d: abs(d["l_h"] - _L_EXP) < 1e-15,
            "current-sheet：L=(μ0n²d_avg·0.45)(ln(2.07/ρ)+0.18ρ)")
check("  └ 最小输入回归：L 分项两路径 + 总长两路径 + SRF 回代",
      has_cross(_v, "两路径", min_checks=3))
run_err("onchip_inductor：工作频率 ≥ SRF", "rf",
        {"op": "onchip_inductor", "n_turns": 6, "w_um": 5, "s_um": 2, "d_out_um": 200,
         "freq_hz": 30e9}, "本模型失效")

print("=" * 70)
print("B4 专项自测：高频（hf，新内核）4 op")
print("=" * 70)

# ---- hf:lc_resonant_amp ---------------------------------------------------
_F0C = 1 / (2 * math.pi * math.sqrt(1e-5 * 1e-10))
_QC = 2 * math.pi * _F0C * 1e-5 / 5
_v = run_ok("lc_resonant_amp：10µH/100pF/5Ω/10mS → A_v0=200、Q=63.2",
            "hf", {"op": "lc_resonant_amp", "l_h": 1e-5, "c_f": 1e-10, "r_s": 5,
                   "gm_s": 0.01, "detune_hz": 1e5},
            lambda d: abs(d["f0_hz"] - _F0C) < 1e-3 and abs(d["q_loaded"] - _QC) < 1e-9
            and abs(d["a_v0"] - 200.0) < 1e-9 and abs(d["bw_hz"] - _F0C / _QC) < 1e-6,
            "R_p=Q²r=L/(Cr)=20kΩ、A_v0=gm·R_p")
check("  └ 最小输入回归：R_p 双路径 + ee:resonance 交叉 + 校准点",
      has_cross(_v, "与 ee:resonance op 交叉", min_checks=3))
run_err("lc_resonant_amp：detune≥f0", "hf",
        {"op": "lc_resonant_amp", "l_h": 1e-5, "c_f": 1e-10, "r_s": 5, "gm_s": 0.01,
         "detune_hz": 1e7}, "必须小于谐振频率")

# ---- hf:mixer -------------------------------------------------------------
_v = run_ok("hf:mixer：10M/15.5M → IF=5.5M、img=21M、G_c=−3dB",
            "hf", {"op": "mixer", "f_rf_hz": 1e7, "f_lo_hz": 1.55e7, "p_rf_dbm": -20,
                   "p_if_dbm": -23, "gm_s": 0.005, "r_load_ohm": 1000},
            lambda d: abs(d["f_if_hz"] - 5.5e6) < 1e-6
            and abs(d["f_image_hz"] - 2.1e7) < 1e-6
            and abs(d["gain_power_meas_db"] + 3.0) < 1e-12
            and abs(d["gain_voltage_model_db"] - 20 * math.log10(2 / math.pi * 5)) < 1e-9,
            "高边注入：f_img=f_LO+f_IF=2f_LO−f_RF；理想模型为无损上限")
check("  └ 最小输入回归：镜像两路径 + rf:mixer 交叉 + 2/π 数值积分",
      has_cross(_v, "与 rf:mixer op 交叉", min_checks=3))
run_err("hf:mixer：f_RF=f_LO", "hf",
        {"op": "mixer", "f_rf_hz": 1e7, "f_lo_hz": 1e7}, "不构成变频")

# ---- hf:hf_power_amp ------------------------------------------------------
_TH = math.radians(60.0)
_IDC = 2 * (math.sin(_TH) - _TH * math.cos(_TH)) / math.pi
_I1 = 2 * (_TH - math.sin(_TH) * math.cos(_TH)) / math.pi
_POUT = 0.5 * _I1 * 23.0
_v = run_ok("hf_power_amp：24V/2A/120°/1V → η=85.95%、R_opt≈58.8Ω",
            "hf", {"op": "hf_power_amp", "vcc": 24, "i_max": 2.0, "conduction_angle_deg": 120,
                   "v_sat": 1.0},
            lambda d: abs(d["p_out_w"] - _POUT) < 1e-9
            and abs(d["eta"] - _POUT / (24 * _IDC)) < 1e-9,
            "I_dc=%.4f A、I_1=%.4f A（余弦脉冲 cosωt−cosθc）" % (_IDC, _I1))
check("  └ 最小输入回归：闭式 vs 数值积分 + η 锚点",
      has_cross(_v, "两路径", min_checks=3))
run_err("hf_power_amp：v_sat≥vcc", "hf",
        {"op": "hf_power_amp", "vcc": 5, "i_max": 1.0, "conduction_angle_deg": 120,
         "v_sat": 6}, "必须 < vcc")

# ---- hf:oscillator --------------------------------------------------------
_CEQ = 1e-8 * 3.9e-8 / (1e-8 + 3.9e-8)
_F0O = 1 / (2 * math.pi * math.sqrt(5e-5 * _CEQ))
_RPO = 50 * 2 * math.pi * _F0O * 5e-5
_TL = 0.015 * _RPO * (1e-8 / (1e-8 + 3.9e-8))
_v = run_ok("oscillator：Colpitts 50µH/10n/39n → f0=252.3kHz、|T|=12.1 起振",
            "hf", {"op": "oscillator", "kind": "colpitts", "l_h": 5e-5, "c1_f": 1e-8,
                   "c2_f": 3.9e-8, "gm_s": 0.015, "q": 50},
            lambda d: abs(d["f0_hz"] - _F0O) < 1e-3 and abs(d["loop_gain"] - _TL) < 1e-9
            and d["oscillates"] is True,
            "C_eq=7.959nF、R_p=%.2fkΩ、F=10/49" % (_RPO / 1e3))
check("  └ 最小输入回归：电抗过零二分 + analog:barkhausen 交叉",
      has_cross(_v, "与 analog:barkhausen op 交叉", min_checks=2))
_v = run_ok("oscillator：晶体 8MHz/Cm=10fF/C0=3p/CL=10p → f_L=8.0031MHz",
            "hf", {"op": "oscillator", "kind": "crystal", "fs_hz": 8e6, "cm_f": 1e-14,
                   "c0_f": 3e-12, "c_load_f": 1e-11},
            lambda d: abs(d["f_load_hz"] - 8e6 * math.sqrt(1 + 1e-14 / 1.3e-11)) < 1e-6
            and d["fs_hz"] < d["f_load_hz"] < d["f_parallel_hz"],
            "精确式 vs 一阶泰勒两路径 + fs<f_L<f_p 序判据")
run_err("oscillator：kind=hartley", "hf",
        {"op": "oscillator", "kind": "hartley"}, "只支持")

print("=" * 70)
print("B4 专项自测：单片机（mcu）5 op")
print("=" * 70)

# ---- mcu:watchdog ---------------------------------------------------------
_v = run_ok("watchdog：LSI 40k/64/624 → 1.000s；反解 reload=624",
            "mcu", {"op": "watchdog", "f_clk_hz": 40000, "prescaler": 64, "reload": 624},
            lambda d: abs(d["t_timeout_s"] - 1.0) < 1e-12,
            "t=(reload+1)·pre/f=625·64/40000")
_v = run_ok("watchdog 反解：t_target=1.0s → reload=624",
            "mcu", {"op": "watchdog", "f_clk_hz": 40000, "prescaler": 64, "t_target_s": 1.0},
            lambda d: d["reload"] == 624, "回代误差 ≤ 半节拍")
check("  └ 最小输入回归：timer_config op 交叉",
      has_cross(_v, "与 timer_config op 交叉", min_checks=2))
run_err("watchdog：IWDG reload=5000 超界", "mcu",
        {"op": "watchdog", "f_clk_hz": 40000, "prescaler": 4, "reload": 5000}, "[0, 4095]")

# ---- mcu:lowpower ---------------------------------------------------------
_v = run_ok("lowpower：stm32f1 stop 8mA×10ms/10ms → 21.986µA、EXTI0 向量 0x08000058",
            "mcu", {"op": "lowpower", "variant": "stm32f1", "mode": "stop", "active_ma": 8.0,
                    "t_active_ms": 10, "t_period_ms": 10000, "battery_mah": 1000},
            lambda d: abs(d["avg_current_ua"] - (80000 + 14 * 9990) / 10000) < 1e-9
            and abs(d["lifetime_h"] - 1000.0 / 0.021986) < 1e-6
            and d.get("primary_wake_vector_addr") == "0x08000058",
            "I_avg=(8mA·10ms+14µA·9990ms)/10000ms；EXTI0=IRQ6（IRQ0 是 WWDG，返单必修 2）")
check("  └ 最小输入回归：power_budget 交叉 + interrupt 唤醒源向量",
      has_cross(_v, "与 power_budget op 交叉", min_checks=2))
run_err("lowpower：t_active>t_period", "mcu",
        {"op": "lowpower", "variant": "stm32f1", "mode": "stop", "active_ma": 1,
         "t_active_ms": 5, "t_period_ms": 1}, "不成立")

# ---- mcu:memory_map -------------------------------------------------------
_v = run_ok("memory_map：位带 0x24/bit6 → 0x22000498",
            "mcu", {"op": "memory_map", "region": "sram", "byte_offset": 36, "bit_num": 6},
            lambda d: d["alias_addr_num"] == 0x22000000 + 36 * 32 + 6 * 4,
            "alias=0x22000000+36·32+6·4")
_v = run_ok("memory_map：解码 0x20000100 → sram + 向量交叉",
            "mcu", {"op": "memory_map", "addr": 0x20000100},
            lambda d: d["decoded_region"] == "sram", "五区域口径")
check("  └ 最小输入回归：interrupt 向量落位交叉（0x08000040∈Flash）",
      has_cross(_v, "与 interrupt op 交叉", min_checks=2))
run_err("memory_map：bit_num=9", "mcu",
        {"op": "memory_map", "region": "sram", "byte_offset": 4, "bit_num": 9}, "[0, 7]")

# ---- mcu:capture_compare --------------------------------------------------
_v = run_ok("capture_compare：72M/72/999/300 → 1kHz、duty=0.3",
            "mcu", {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000,
                    "prescaler": 72, "arr": 999, "ccr": 300,
                    "r_in_ohm": 5000, "c_hold_f": 8e-12},
            lambda d: abs(d["f_pwm_hz"] - 1000.0) < 1e-9 and abs(d["duty"] - 0.3) < 1e-12
            and abs(d["t_high_s"] - 3e-4) < 1e-9,
            "f=f_clk/(pre·(arr+1))、t_high=ccr·pre/f")
check("  └ 最小输入回归：timer_config 交叉 + adc 采样窗",
      has_cross(_v, "与 timer_config op 交叉", min_checks=3))
run_err("capture_compare：ccr>arr", "mcu",
        {"op": "capture_compare", "mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72,
         "arr": 99, "ccr": 100}, "[0, arr=99]")

# ---- mcu:adc_impedance ----------------------------------------------------
_TS_EXP = 13 * math.log(2) * 6000 * 8e-12
_v = run_ok("adc_impedance：12bit/8pF/5k(+1k) → t=0.4325µs、9τ 交叉",
            "mcu", {"op": "adc_impedance", "n_bits": 12, "c_hold_f": 8e-12,
                    "r_source_ohm": 5000},
            lambda d: abs(d["t_settle_s"] - _TS_EXP) < 1e-18,
            "t=(n+1)·ln2·R·C，adc_spec 9τ 口径差 0.12%")
_v = run_ok("adc_impedance：采样窗 1µs → R_max≈12.87kΩ",
            "mcu", {"op": "adc_impedance", "n_bits": 12, "c_hold_f": 8e-12,
                    "r_source_ohm": 5000, "t_sample_s": 1e-6},
            lambda d: abs(d["r_max_ohm"] - (1e-6 / (13 * math.log(2) * 8e-12) - 1000)) < 1e-6,
            "R_max=t/((n+1)·ln2·C)−r_switch")
check("  └ 最小输入回归：指数判据 + adc 9τ 交叉 + 回代",
      has_cross(_v, "与 adc op 交叉", min_checks=2))
run_err("adc_impedance：n_bits=0", "mcu",
        {"op": "adc_impedance", "n_bits": 0, "c_hold_f": 8e-12, "r_source_ohm": 100}, "[1, 24]")

# ------------------------------------------------------------------
print("=" * 70)
print("B4 专项自测（14 op）：共 %d 项检查，失败 %d 项" % (CHECKS, len(FAILURES)))
for f in FAILURES:
    print("  失败：%s" % f)
sys.exit(1 if FAILURES else 0)
