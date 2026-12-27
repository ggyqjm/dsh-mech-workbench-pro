#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B3 专项自测（v1.4.0）：模拟/数字/IC 的 16 个新 op。

裁决口径：本文件**不注册进 run_all**（保持 28 项出口口径不变），每批独立跑、单独交日志。
每个 op：≥1 条手算数值断言 + ≥1 条边界可读报错断言 + 1 条最小输入回归
（≥2 条 checks 且含指定交叉——B2 返单后的固定模式）；内核 checks 必须全绿。

跑法：python test/cases/b3_cases.py     （退出码 0=全过，1=有失败）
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
            and any(keyword in c["name"] and c["pass"] for c in checks))


# ------------------------------------------------------------------ analog
_v = run_ok("diff_amp_cmrr：模型式 iss=2e-4/kn=1e-4/wl=20 → Adm=316.23、CMRR=62.04dB",
            "analog", {"op": "diff_amp_cmrr", "iss": 2e-4, "kn": 1e-4, "wl": 20,
                       "lambda": 0.02, "ro_tail": 1e6, "delta_vth": 0.005},
            lambda d: abs(d["adm_vv"] - 316.2277660168379) < 1e-9
            and abs(d["acm_vv"] + 0.25) < 1e-9
            and abs(d["cmrr_db"] - 62.04119982655925) < 1e-9
            and d["vos_input_v"] == 0.005,
            "Adm=gm·ro=316.23、Acm=−ro/(2ro_tail)=−0.25、CMRR=2gm·ro_tail")
check("  └ 最小输入回归：≥2 checks 且含 diff_pair 交叉",
      has_cross(_v, "diff_pair"))
_v = run_ok("diff_amp_cmrr：增益式 adm=100/acm=0.01 → CMRR=1e4（80dB）",
            "analog", {"op": "diff_amp_cmrr", "adm_vv": 100.0, "acm_vv": 0.01},
            lambda d: abs(d["cmrr_vv"] - 1e4) < 1e-6 and abs(d["cmrr_db"] - 80.0) < 1e-9,
            "CMRR=|Adm/Acm|")
check("  └ 含 cmrr_psrr 交叉（Acm=1/(2gm·ro_tail) 约定）",
      has_cross(_v, "cmrr_psrr"))
run_err("diff_amp_cmrr：缺 ro_tail", "analog",
        {"op": "diff_amp_cmrr", "iss": 2e-4, "kn": 1e-4, "wl": 20}, "ro_tail")

_v = run_ok("schmitt：r1=10k/r2=20k/vom=12 → VT±=±8V、回差 16V",
            "analog", {"op": "schmitt", "r1": 1e4, "r2": 2e4, "vom": 12.0},
            lambda d: abs(d["vt_plus_v"] - 8.0) < 1e-9
            and abs(d["vt_minus_v"] + 8.0) < 1e-9
            and abs(d["hysteresis_v"] - 16.0) < 1e-9,
            "VT±=±R2/(R1+R2)·Vom，回差=2·R2/(R1+R2)·Vom")
check("  └ 最小输入回归：含行为级仿真交叉（数值翻转点=解析门限）",
      has_cross(_v, "行为级仿真交叉"))
_v = run_ok("schmitt：vref=2 → 门限上移 VT+=8.667/VT−=−7.333、回差不变 16V",
            "analog", {"op": "schmitt", "r1": 1e4, "r2": 2e4, "vom": 12.0, "vref": 2.0},
            lambda d: abs(d["vt_plus_v"] - 26.0 / 3.0) < 1e-9
            and abs(d["vt_minus_v"] + 22.0 / 3.0) < 1e-9
            and abs(d["hysteresis_v"] - 16.0) < 1e-9,
            "Vref 只平移窗口不改回差")
run_err("schmitt：缺 r2", "analog", {"op": "schmitt", "r1": 1e4, "vom": 12.0}, "r2")

_v = run_ok("barkhausen：文氏桥 r=1k/c=15.9nF/a=3.2 → f0≈10.01kHz、|T|=1.0667",
            "analog", {"op": "barkhausen", "kind": "wien", "r": 1000.0, "c": 15.9e-9,
                       "a": 3.2},
            lambda d: abs(d["f0_hz"] - 10009.744848546878) < 1e-6
            and abs(d["t_mag"] - 3.2 / 3.0) < 1e-12 and d["oscillates"] is True,
            "f0=1/(2πRC)、T=A/3")
check("  └ 最小输入回归：含 f0/T 双路径解析-数值交叉",
      has_cross(_v, "两路径"))
_v = run_ok("barkhausen：direct |T|=1.2、∠T=0 → 起振、裕度 1.584dB",
            "analog", {"op": "barkhausen", "kind": "direct", "t_mag": 1.2,
                       "t_phase_deg": 0.0, "f0_hz": 1000.0},
            lambda d: d["oscillates"] is True
            and abs(d["margin_db"] - 20.0 * math.log10(1.2)) < 1e-9,
            "幅度/相位判据机械验证（裸环路增益无交叉 op，声明口径）")
run_err("barkhausen：kind 非法", "analog",
        {"op": "barkhausen", "kind": "lc", "r": 1000.0, "c": 15.9e-9, "a": 3.2},
        "只支持 wien / direct")

# ------------------------------------------------------------------ digital
_v = run_ok("adc_dac：n=12/vref=2.5 → LSB=610.35µV、SQNR=74.0dB",
            "digital", {"op": "adc_dac", "n_bits": 12, "vref": 2.5},
            lambda d: abs(d["lsb_v"] - 2.5 / 4096.0) < 1e-15
            and abs(d["sqnr_db"] - 74.0) < 1e-9
            and d["levels"] == 4096,
            "LSB=vref/2ⁿ、SQNR=6.02n+1.76")
check("  └ 最小输入回归：含 dsp:quantization_error 嵌套交叉",
      has_cross(_v, "quantization_error"))
_v = run_ok("adc_dac：SAR f_clk=10MHz → t_conv=1.2µs、fs_max=833.3kHz",
            "digital", {"op": "adc_dac", "n_bits": 12, "vref": 2.5, "arch": "sar",
                        "f_clk": 1e7},
            lambda d: abs(d["t_conv_s"] - 12e-7) < 1e-15
            and abs(d["fs_max_hz"] - 1e7 / 12.0) < 1e-6,
            "t_conv=n/f_clk")
run_err("adc_dac：n_bits=0", "digital", {"op": "adc_dac", "n_bits": 0, "vref": 2.5},
        "应为 [1,24]")

_v = run_ok("memory_size：64×4 → addr_bits=6、256bit、浪费 0",
            "digital", {"op": "memory_size", "depth": 64, "width": 4},
            lambda d: d["addr_bits"] == 6 and d["total_bits"] == 256
            and abs(d["waste_ratio"]) < 1e-12,
            "addr=⌈log2 depth⌉")
check("  └ 最小输入回归：含 encoder_decoder 行译码交叉（one-hot 穷举）",
      has_cross(_v, "encoder_decoder"))
_v = run_ok("memory_size：32×4 单颗 → 2 颗 512bit ≥ 目标 256bit",
            "digital", {"op": "memory_size", "depth": 64, "width": 4,
                        "unit_depth": 32, "unit_width": 4},
            lambda d: d["n_chips"] == 2, "行扩展×2")
run_err("memory_size：depth=0", "digital", {"op": "memory_size", "depth": 0, "width": 4},
        "depth")

_v = run_ok("level_interface：ttl5v→cmos5v → NMH=−1.1V、上拉 Rp∈[287.5, 1.5e6]Ω",
            "digital", {"op": "level_interface", "driver": "ttl5v", "receiver": "cmos5v"},
            lambda d: abs(d["nmh_v"] + 1.1) < 1e-9 and abs(d["nml_v"] - 1.1) < 1e-9
            and d["matched"] is False and d["pullup_needed"] is True
            and abs(d["rp_min_ohm"] - 287.5) < 1e-6
            and abs(d["rp_max_ohm"] - 1.5e6) < 1e3,
            "不匹配是合法结论（data+warning），不做成红 check")
check("  └ 最小输入回归：含上拉中值回代（高/低两态约束）",
      has_cross(_v, "上拉中值回代"))
_v = run_ok("level_interface：lvcmos33→lvcmos33 → 匹配（NMH=1.2V）、无需上拉",
            "digital", {"op": "level_interface", "driver": "lvcmos33",
                        "receiver": "lvcmos33"},
            lambda d: abs(d["nmh_v"] - 1.2) < 1e-9 and d["matched"] is True
            and d["pullup_needed"] is False,
            "同族直连")
run_err("level_interface：driver 非法", "digital",
        {"op": "level_interface", "driver": "ecl", "receiver": "cmos5v"},
        "driver 只支持")

_v = run_ok("encoder_decoder：[0,0,1,0,0,0,1,0] → I6 优先 → 码 110、index=6",
            "digital", {"op": "encoder_decoder", "mode": "encoder",
                        "inputs": [0, 0, 1, 0, 0, 0, 1, 0]},
            lambda d: d["index"] == 6 and d["code"] == [1, 1, 0] and d["valid"] is True,
            "优先级=最高置位下标")
check("  └ 最小输入回归：含 gate_sim 全 256 组合交叉（out2/out1/out0）",
      has_cross(_v, "gate_sim", min_checks=4))
_v = run_ok("encoder_decoder：decoder in_bits=3/addr=5 → 8 路 one-hot",
            "digital", {"op": "encoder_decoder", "mode": "decoder", "in_bits": 3,
                        "addr": 5},
            lambda d: d["outputs"] == 8 and d["onehot_table"][0]["outputs"][5] == 1,
            "译码 one-hot")
run_err("encoder_decoder：inputs 长度≠8", "digital",
        {"op": "encoder_decoder", "mode": "encoder", "inputs": [0, 1, 2]}, "长度 8")

# ------------------------------------------------------------------ ic（analog_ic）
_v = run_ok("single_stage：CS kn=1e-4/WL=10/Vov=0.2/λ=0.05/VDS=0.5 → Av=−200",
            "ic", {"op": "single_stage", "kind": "cs", "kn": 1e-4, "wl": 10,
                   "vov": 0.2, "lambda": 0.05, "vds": 0.5},
            lambda d: abs(d["gm_s"] - 2.05e-4) < 1e-12
            and abs(d["av_vv"] + 200.0) < 1e-6
            and abs(d["ro_ohm"] - 1.0 / (0.05 * 0.5 * (1e-4 * 10) * (0.2 ** 2) * 1.025)) < 1e-6,
            "gm=knWL·Vov(1+λVDS)、ro=1/(λ·ID)，Av=-2/(λVov)=-200")
check("  └ 最小输入回归：含 semi:mos_op 交叉（gm/ro 同工作点）",
      has_cross(_v, "mos_op"))
_v = run_ok("single_stage：cascode → Rout≈gm·ro² 量级（1.9707e8 Ω）",
            "ic", {"op": "single_stage", "kind": "cascode", "kn": 1e-4, "wl": 10,
                   "vov": 0.2, "lambda": 0.05, "vds": 0.5},
            lambda d: abs(d["rout_ohm"] - 197073170.73170733) < 1e3
            and abs(d["av_vv"] + 40400.0) < 1.0,
            "ro=1/(λ·ID)；Rout=2ro+gm·ro²")
run_err("single_stage：lambda=0", "ic",
        {"op": "single_stage", "kind": "cs", "kn": 1e-4, "wl": 10, "vov": 0.2,
         "lambda": 0}, "必须 > 0")

_v = run_ok("miller_comp：gm1=1m/gm2=2m/Cc=1p/CL=2p → GBW=159.15MHz、SR=20V/µs",
            "ic", {"op": "miller_comp", "gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12,
                   "cl": 2e-12, "i_tail": 2e-5},
            lambda d: abs(d["gbw_hz"] - 1e-3 / (2.0 * math.pi * 1e-12)) < 1e-3
            and abs(d["fz_hz"] - 2e-3 / (2.0 * math.pi * 1e-12)) < 1e-3
            and abs(d["sr_v_s"] - 2e7) < 1e3,
            "GBW=gm1/(2πCc)、fz=gm2/(2πCc)（RHP）")
check("  └ 最小输入回归：含 ic:slew_rate 交叉（SR 同式，_no_cross 防递归）",
      has_cross(_v, "slew_rate"))
_v = run_ok("miller_comp：Rz=1kΩ > 1/gm2=500Ω → 零点搬入左半平面",
            "ic", {"op": "miller_comp", "gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12,
                   "cl": 2e-12, "i_tail": 2e-5, "rz_ohm": 1000.0},
            lambda d: d["fz_lhp"] is True and d["fz_hz"] < 0,
            "fz=1/(2πCc(1/gm2−Rz))<0")
run_err("miller_comp：缺 i_tail", "ic",
        {"op": "miller_comp", "gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12, "cl": 2e-12},
        "i_tail")

_v = run_ok("slew_rate：20µA/1pF/vstep=2 → SR=20V/µs、t_slew=0.1µs",
            "ic", {"op": "slew_rate", "i_tail": 2e-5, "cc": 1e-12, "vstep": 2.0},
            lambda d: abs(d["sr_v_s"] - 2e7) < 1e6 and abs(d["t_slew_s"] - 1e-7) < 1e-15,
            "SR=I_tail/Cc")
check("  └ 最小输入回归：含 ic:miller_comp 交叉（SR 同式）",
      has_cross(_v, "miller_comp"))
_v = run_ok("slew_rate：gbw=159MHz → 建立到 0.1% = 压摆段+τ·ln(1000)",
            "ic", {"op": "slew_rate", "i_tail": 2e-5, "cc": 1e-12, "vstep": 2.0,
                   "gbw_hz": 1.59e8},
            lambda d: abs(d["tau_s"] - 1.0 / (2.0 * math.pi * 1.59e8)) < 1e-15
            and d["t_settle_s"] > d["t_slew_s"],
            "两段构成")
run_err("slew_rate：缺 vstep", "ic",
        {"op": "slew_rate", "i_tail": 2e-5, "cc": 1e-12}, "vstep")

_v = run_ok("bandgap：n=8/T0=300.15K → ΔVBE=53.78mV、K≈10、Vref=1.2581V",
            "ic", {"op": "bandgap", "n": 8, "t_c": 27, "vbe0": 0.72},
            lambda d: abs(d["dvbe_v"] - 0.025864925786328753 * math.log(8.0)) < 1e-12
            and abs(d["vref_v"] - 1.2581149345313427) < 1e-9
            and abs(d["tc_mv_c"]) < 1e-9,
            "Vref=VBE+K·VT·ln(n)（K 按零 TC 解出）")
check("  └ 最小输入回归：含 semi:tempco 交叉（VBE 外推同一口径）",
      has_cross(_v, "tempco"))
run_err("bandgap：n=1", "ic", {"op": "bandgap", "n": 1}, "应在 (1,64]")

_v = run_ok("sc_circuit：1pF@1MHz → Req=1MΩ、kT/C=64.4µV rms",
            "ic", {"op": "sc_circuit", "c_f": 1e-12, "f_clk": 1e6},
            lambda d: abs(d["req_ohm"] - 1e6) < 1e-6
            and abs(d["ktc_uv_rms"] - 64.35795988065502) < 1e-6,
            "Req=1/(fC)")
check("  └ 最小输入回归：≥2 checks（Req 两路径 + kT/C 锚点）",
      has_cross(_v, "两路径"))
_v = run_ok("sc_circuit：电荷注入 W=2µm/L=0.18µm → ΔV≈0.97mV（半分模型）",
            "ic", {"op": "sc_circuit", "c_f": 1e-12, "f_clk": 1e6, "w_um": 2.0,
                   "l_um": 0.18, "cox_f2": 8.6e-3, "c_load_f": 2e-12, "vdd": 1.8,
                   "vth": 0.4},
            lambda d: abs(d["dv_inj_v"] - 8.6e-3 * 2e-6 * 0.18e-6 * 1.4 / (2 * 2e-12)) < 1e-9,
            "Qch=Cox·W·L·(VDD−VTH)")
run_err("sc_circuit：c_f<0", "ic", {"op": "sc_circuit", "c_f": -1, "f_clk": 1e6},
        "必须 > 0")

# ------------------------------------------------------------------ ic（digital_ic）
_v = run_ok("tg_dynamic：kn=1e-4/WL=5/VDD=1.8/VTH=0.4 → TG Ron=2kΩ（中点口径）",
            "ic", {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4},
            lambda d: abs(d["ron_tg_ohm"] - 2000.0) < 1e-6
            and abs(d["ron_n_ohm"] - 4000.0) < 1e-6,
            "Ron_n=1/(knWL(VDD−VTH−Vout))")
check("  └ 最小输入回归：含 semi:mos_op 三极管区 gds 交叉",
      has_cross(_v, "mos_op"))
_v = run_ok("tg_dynamic：50fF 节点、1pA 泄漏 → 跌 10%（0.18V）保持 9ms",
            "ic", {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4,
                   "c_node_f": 50e-15, "i_leak_a": 1e-12},
            lambda d: abs(d["t_hold_s"] - 9e-3) < 1e-12,
            "t=C·ΔV允许/I_leak（50fF·0.18V/1pA=9ms；nA 级泄漏才到 µs）")
run_err("tg_dynamic：vth≥vdd", "ic",
        {"op": "tg_dynamic", "kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 2.0},
        "应在 (0, VDD)")

_v = run_ok("low_power：α=0.1/50fF/1V/1GHz/i_leak=1µA → P_total=6µW",
            "ic", {"op": "low_power", "f": 1e9, "c_load": 50e-15, "vdd": 1.0,
                   "alpha": 0.1, "i_leak": 1e-6, "i_leak_off": 1e-9,
                   "duty_active": 0.5},
            lambda d: abs(d["p_dyn_w"] - 5e-6) < 1e-15
            and abs(d["p_static_w"] - 1e-6) < 1e-15
            and abs(d["p_total_w"] - 6e-6) < 1e-15
            and abs(d["gating_save_w"] - 0.5e-6 * (1.0 - 0.001)) < 1e-18,
            "P_dyn=αCV²f、门控省 (1−duty)·V·ΔI_leak")
check("  └ 最小输入回归：含 semi:power 交叉（三量一致）",
      has_cross(_v, "power"))
run_err("low_power：alpha>1", "ic",
        {"op": "low_power", "f": 1e9, "c_load": 50e-15, "vdd": 1.0, "alpha": 1.5},
        "应在 [0,1]")

_v = run_ok("dft：2000FF/50000 门/1000 图样@10MHz → t_test≈0.2001s",
            "ic", {"op": "dft", "n_ff": 2000, "n_gates": 50000, "patterns": 1000,
                   "p_detect": 0.6, "f_shift_hz": 1e7},
            lambda d: abs(d["t_test_s"] - 0.2001) < 1e-9
            and d["total_faults"] == 2 * 52000,
            "每图样移位 2000 拍+捕获 1 拍")
check("  └ 最小输入回归：≥3 checks（时间构成+FC 两路径+饱和锚点）",
      has_cross(_v, "两路径", min_checks=3))
# B3 返单必修 1 参数化回归：k·ln(1−p) ∈ (−700,−36.7) 的合法输入（1−x 饱和区，
# 原 −700 门限下「FC 增量为正」在此区间误报失败；修复后 log 域单调锚点应全过）
for _k, _p in ((200, 0.5), (500, 0.6), (100, 0.9)):
    run_ok("dft 返单回归：patterns=%d/p=%.1f（k·ln(1−p)=%.1f，1−x 饱和区）"
           % (_k, _p, _k * math.log(1.0 - _p)),
           "ic", {"op": "dft", "n_ff": 2000, "n_gates": 50000, "patterns": _k,
                  "p_detect": _p, "f_shift_hz": 1e7},
           lambda d, _k=_k: d["fc_est"] == 1.0 and d["undetected_faults"] < 1e-40
           and d["patterns"] == _k,
           "FC 饱和为 1 但锚点在 log 域判单调（ΔFC=0 属下溢非失效）")
run_err("dft：p_detect=1.0", "ic",
        {"op": "dft", "n_ff": 2000, "n_gates": 50000, "patterns": 1000,
         "p_detect": 1.0}, "应在 (0,1)")

_v = run_ok("crosstalk：L=100µm/w=100n/s=100n/h=200n → ΔVv=0.667V、延时+400%",
            "ic", {"op": "crosstalk", "length_um": 100, "width_nm": 100,
                   "spacing_nm": 100, "h_nm": 200, "dv_aggr": 1.0},
            lambda d: abs(d["noise_v"] - 2.0 / 3.0) < 1e-9
            and abs(d["delay_infl_pct"] - 400.0) < 1e-6,
            "Cc=2·Cg（s=h/2）→ 分压 2/3")
check("  └ 最小输入回归：含 semi:parasitic 交叉（同几何 Cc）",
      has_cross(_v, "parasitic"))
_v = run_ok("crosstalk：直接式 Cc=20fF/Cg=50fF → ΔVv=0.2857V",
            "ic", {"op": "crosstalk", "c_coup_f": 2e-14, "c_gnd_f": 5e-14,
                   "dv_aggr": 1.0},
            lambda d: abs(d["noise_v"] - 2.0 / 7.0) < 1e-12,
            "分压比 Cc/(Cc+Cg)")
run_err("crosstalk：缺 h_nm", "ic",
        {"op": "crosstalk", "length_um": 100, "width_nm": 100, "spacing_nm": 100},
        "h_nm")

# ------------------------------------------------------------------
print("=" * 70)
print("B3 专项自测（16 op）：共 %d 项检查，失败 %d 项" % (CHECKS, len(FAILURES)))
for f in FAILURES:
    print("  失败：%s" % f)
sys.exit(1 if FAILURES else 0)
