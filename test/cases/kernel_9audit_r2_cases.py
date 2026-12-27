# -*- coding: utf-8 -*-
"""9 内核第二轮逐 op 普查回归：边界/数值契约/退化分支（独立解析期望）。"""
import json, math, os, subprocess, sys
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
    print(("PASS " if cond else "FAIL ") + name + ("  " + str(msg) if msg else ""))
    if not cond: fails.append(name)
def okall(r): return bool(r.get("ok")) and all(c.get("pass") for c in r.get("checks", []))
def err(r, sub): return r.get("ok") is False and sub in str(r.get("error", ""))

# ---------------- signal ----------------
r = run("signal", {"op": "filter_design", "mode": "iir", "type": "ellip", "fs": 8000, "fc": 1000, "order": 1, "rp": 1, "rs": 40})
ck("signal:ellip order=1 不除零且全 check 通过", okall(r), r.get("error", ""))
r = run("signal", {"op": "filter_design", "mode": "iir", "type": "butter", "fs": 8000, "fc": 1500, "order": 4})
ck("signal:butter fc=1500 探针不越过 Nyquist", okall(r), r.get("error", ""))
r = run("signal", {"op": "multirate", "mode": "decimate", "x": list(range(10)), "factor": 3})
ck("signal:decimate N=10,L=3 输出 ceil(10/3)=4 点", r.get("ok") and r["data"]["len_y"] == 4 and len(r["data"]["y"]) == 4, r.get("error", ""))
x17 = [math.cos(2 * math.pi * 8 * i / 17) for i in range(17)]
r = run("signal", {"op": "psd_welch", "fs_hz": 1700, "x": x17, "segment": 17, "overlap": 0, "window": "boxcar"})
ck("signal:Welch 奇数段最高非 Nyquist bin 归一正确、Parseval=0.5",
   okall(r) and abs(r["data"]["total_power"] - 0.5) < 1e-9 and len(r["data"]["psd"]) == 9, r.get("error", ""))
r = run("signal", {"op": "dft", "x": list(range(1, 17)), "fundamental_bin": 2, "harmonics": 4})
ck("signal:DFT THD 谐波越过 Nyquist 直接拒绝", err(r, "Nyquist"), r.get("error", ""))
r = run("signal", {"op": "statespace", "A": [[0, 1], [-1, -2]], "B": [[0], [1]], "C": [[1, 0]], "tf": {"num": [1], "den": [1, 2, 1, 0]}})
ck("signal:statespace A 阶数与 tf 阶数冲突拒绝", err(r, "阶数必须一致"), r.get("error", ""))

# ---------------- digital ----------------
r = run("digital", {"op": "msi_logic", "chip": "74ls138", "address": "101"})
ck("digital:74LS138 3 位串 '101' 按二进制=5 选中 Y5", r.get("ok") and r["data"]["address"] == 5 and r["data"]["selected_output"] == "Y5", r.get("error", ""))
r = run("digital", {"op": "truth_table", "vars": ["a", "b"], "expr": "a & b", "dontcares": [3]})
ck("digital:truth_table expr+don't-care 冲突拒绝", err(r, "不能再给 dontcares"), r.get("error", ""))
r = run("digital", {"op": "level_interface", "driver": "ttl5v", "receiver": "cmos5v", "fanout": 1.5})
ck("digital:level_interface fanout 非整数拒绝", err(r, "fanout 必须是整数"), r.get("error", ""))
r = run("digital", {"op": "memory_size", "depth": 1, "width": 8})
ck("digital:memory_size depth=1（地址 0 位）正常", okall(r), r.get("error", ""))

# ---------------- mcu ----------------
r = run("mcu", {"op": "uart_baud", "variant": "stm32", "pclk_hz": 72e6, "baud": 115200})
ck("mcu:STM32 72M/115200 OVER16 → BRR=0x271(625)、mantissa=39/fraction=1",
   r.get("ok") and r["data"]["brr"] == 625 and r["data"]["mantissa"] == 39 and r["data"]["fraction"] == 1 and abs(r["data"]["baud_actual"] - 115200) < 1e-6, r.get("error", ""))
r = run("mcu", {"op": "uart_baud", "variant": "stm32", "pclk_hz": 72e6, "baud": 115200, "oversampling": 8})
ck("mcu:STM32 OVER8 → BRR=1249、mantissa=78/fraction=1", r.get("ok") and r["data"]["brr"] == 1249 and r["data"]["mantissa"] == 78 and r["data"]["fraction"] == 1, r.get("error", ""))
r = run("mcu", {"op": "watchdog", "f_clk_hz": 40000, "prescaler": 64, "reload": 1250, "t_target_s": 2})
ck("mcu:watchdog 同时给 reload 与 t_target 不崩、告警且保留 reload",
   r.get("ok") and r["data"]["reload"] == 1250 and "t_target_s" in " ".join(r.get("warnings", [])), r.get("error", ""))
r = run("mcu", {"op": "lowpower", "variant": "mcs51", "mode": "idle", "active_ma": 10, "t_active_ms": 100, "t_period_ms": 100})
ck("mcu:lowpower 100% 活动（休眠 0 ms）正常", okall(r) and r["data"]["t_sleep_ms"] == 0, r.get("error", ""))
r = run("mcu", {"op": "power_budget", "modes": [{"name": "x", "current_ma": 0, "time_ms": 10}], "battery_mah": 100})
ck("mcu:power_budget 零平均电流不除零、lifetime_h=None", r.get("ok") and r["data"]["lifetime_h"] is None and "warnings" in r, r.get("error", ""))
r = run("mcu", {"op": "pwm_config", "f_clk_hz": 1e6, "prescaler": 1, "f_target_hz": 2e6})
ck("mcu:pwm_config 目标高于计数时钟拒绝（TOP<0）", err(r, "TOP"), r.get("error", ""))
r = run("mcu", {"op": "i2c_timing", "mode": "standard", "vdd": 3.3, "vol": 3.3})
ck("mcu:i2c_timing vol 必须 < vdd", err(r, "vol"), r.get("error", ""))

# ---------------- ic ----------------
r = run("ic", {"op": "sc_circuit", "c_f": 1e-12, "f_clk": 1e6, "dv": 0})
ck("ic:sc_circuit dv=0 拒绝（不除零）", err(r, "dv"), r.get("error", ""))
r = run("ic", {"op": "tg_dynamic", "kn": 1e-4, "wl": 10, "vdd": 1.8, "vth": 1.0})
ck("ic:tg_dynamic VTH≥VDD/2 两管均关断拒绝", err(r, "两管均关断") or err(r, "均关断"), r.get("error", ""))
r = run("ic", {"op": "low_power", "f": 1e6, "c_load": 1e-12, "vdd": 1.8, "i_leak": -1e-9})
ck("ic:low_power 负漏电拒绝", err(r, "i_leak"), r.get("error", ""))
r = run("ic", {"op": "low_power", "f": 1e6, "c_load": 1e-12, "vdd": 1.8, "duty_active": 0.5, "i_leak": 1e-6, "i_leak_off": 1e-6})
ck("ic:low_power 漏电相等时门控节省=0 允许", okall(r) and r["data"]["gating_save_w"] == 0, r.get("error", ""))
r = run("ic", {"op": "dft", "n_ff": 100, "n_gates": 5000, "patterns": 100, "p_detect": 0.95, "n_chains": 1.5})
ck("ic:dft n_chains 非整数拒绝", err(r, "整数"), r.get("error", ""))
import time
t0 = time.time(); r = run("ic", {"op": "miller_comp", "gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12, "cl": 2e-12, "i_tail": 2e-5})
ck("ic:miller_comp 无递归栈溢出、快速返回", okall(r) and time.time() - t0 < 5, r.get("error", ""))

# ---------------- analog ----------------
r = run("analog", {"op": "bode_stability", "poles_hz": [1, 2, 4, 8, 16], "dc_gain": 1000})
if r.get("ok"):
    # 独立解析：1000/∏sqrt(1+(f/p)^2)=1 的 f，相位=−Σatan(f/p)（展开，不回卷）
    lo, hi = 1e-6, 1e6
    for _ in range(200):
        mid = math.sqrt(lo * hi)
        g = 1000.0
        for p in (1, 2, 4, 8, 16): g /= math.sqrt(1 + (mid / p) ** 2)
        if g > 1: lo = mid
        else: hi = mid
    f_u = math.sqrt(lo * hi)
    ph = -sum(math.degrees(math.atan(f_u / p)) for p in (1, 2, 4, 8, 16))
    ck("analog:bode_stability 5 极点展开相位（<−180° 不回卷）",
       abs(r["data"]["phase_at_unity_deg"] - ph) < 1e-3 and r["data"]["stable"] is False,
       "got=%s want=%.4f" % (r["data"]["phase_at_unity_deg"], ph))
else:
    ck("analog:bode_stability 5 极点展开相位（<−180° 不回卷）", False, r.get("error", ""))
r = run("analog", {"op": "bjt_amp", "config": "ce", "vcc": 12, "r1": 100e3, "r2": 20e3, "rc": 0, "re": 1e3, "beta": 100})
ck("analog:bjt_amp rc=0 且无 rl（输出无导纳）拒绝", err(r, "输出节点"), r.get("error", ""))

# ---------------- process ----------------
r = run("process", {"op": "epitaxy", "rate_um_min": 1.0, "r0_um_min": 1e3, "ea_ev": 1.0, "t_c": 900, "t_min": 10})
ck("process:epitaxy rate_um_min 与 r0 互斥拒绝", err(r, "互斥"), r.get("error", ""))
r = run("process", {"op": "cmos_flow", "steps": [{"name": "x", "kind": "ox", "mask": 1, "t_c": 900, "t_min": -5}]})
ck("process:cmos_flow 负热预算 t_min 拒绝", err(r, "不能为负"), r.get("error", ""))
r = run("process", {"op": "mask", "wavelength_nm": 193, "na": 1.35, "feature_nm": 45, "sigma_a_nm": 2})
ck("process:mask 缺省 sigma_b=0（不复制 sigma_a）→ σ_total=2 nm",
   r.get("ok") and r["data"]["sigma_b_nm"] == 0 and abs(r["data"]["sigma_total_nm"] - 2.0) < 1e-12, r.get("error", ""))

# ---------------- concept ----------------
r = run("concept", {"op": "claim_judge", "course": "analog", "claim": "温度升高二极管压降增大；量子霍尔效应电阻等于冯克利青常数"})
ck("concept:复合命题部分子句未命中 → unknown 而非整句弱匹配 verdict",
   r.get("ok") and r["data"]["verdict"] == "unknown" and len(r["data"]["unmatched_clauses"]) == 1, r.get("error", ""))

# ---------------- dsp ----------------
r = run("dsp", {"op": "circular_conv", "x": [1, 2], "h": [1], "n_out": 3.5})
ck("dsp:circular_conv n_out 非整数拒绝", err(r, "整数"), r.get("error", ""))
r = run("dsp", {"op": "window_compare", "n": 100.5})
ck("dsp:window_compare n 非整数拒绝", err(r, "整数"), r.get("error", ""))
r = run("dsp", {"op": "frequency_sampling", "h_mag": [1.0] * 7 + [0.0] * 9})
ck("dsp:frequency_sampling 偶数 N=16 Type II 实对称", okall(r), r.get("error", ""))

print("CHECKS=%d FAILED=%d" % (n, len(fails)))
sys.exit(1 if fails else 0)
