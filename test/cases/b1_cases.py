#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""B1 专项自测（v1.4.0）：电路/信号/电磁/通信/DSP 的 19 个新 op。

裁决口径：本文件**不注册进 run_all**（保持 28/29 项出口口径不变），每批独立跑、单独交日志。
每个 op：≥1 条手算数值断言 + ≥1 条边界可读报错断言；内核 checks 必须全绿（交叉复核在内核侧）。

跑法：python test/cases/b1_cases.py     （退出码 0=全过，1=有失败）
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


# ------------------------------------------------------------------ ee
run_ok("mutual_inductance：l1=0.1,l2=0.4,k=0.5 → M=0.1、L顺=0.7、L反=0.3",
       "ee", {"op": "mutual_inductance", "l1": 0.1, "l2": 0.4, "k": 0.5,
              "f_hz": 50, "i1": 1.0},
       lambda d: abs(d["m_h"] - 0.1) < 1e-9 and abs(d["l_series_aiding_h"] - 0.7) < 1e-9
       and abs(d["l_series_opposing_h"] - 0.3) < 1e-9
       and abs(d["u_m2_v"] - 2 * math.pi * 50 * 0.1) < 1e-9,
       "M=0.1H、L顺=0.7H、L反=0.3H、U_M=31.416V")
run_ok("mutual_inductance：只给 m=0.1 反推 k=0.5",
       "ee", {"op": "mutual_inductance", "l1": 0.1, "l2": 0.4, "m": 0.1},
       lambda d: abs(d["k"] - 0.5) < 1e-9)
run_err("mutual_inductance：k>1 给物理不可能报错",
        "ee", {"op": "mutual_inductance", "l1": 0.1, "l2": 0.4, "k": 1.2}, "[0,1]")
run_err("mutual_inductance：k 与 m 都缺",
        "ee", {"op": "mutual_inductance", "l1": 0.1, "l2": 0.4}, "至少给一个")

run_ok("nonsinusoidal_rms：基波1+三次0.3 → RMS=√0.545、THD=0.3",
       "ee", {"op": "nonsinusoidal_rms",
              "harmonics": [{"n": 1, "amp": 1}, {"n": 3, "amp": 0.3}]},
       lambda d: abs(d["rms"] - math.sqrt(0.545)) < 1e-6 and abs(d["thd"] - 0.3) < 1e-9,
       "RMS=%.6f" % math.sqrt(0.545))
run_ok("nonsinusoidal_rms：values 路径（±1 方波）RMS=1",
       "ee", {"op": "nonsinusoidal_rms", "values": [1, -1, 1, -1]},
       lambda d: abs(d["rms"] - 1.0) < 1e-12)
run_err("nonsinusoidal_rms：无基波 THD 无定义",
        "ee", {"op": "nonsinusoidal_rms", "harmonics": [{"n": 2, "amp": 1}]}, "缺少基波")

run_ok("convolution_continuous：e^{-2t}*1 在 t=1 → (1−e^{-2})/2",
       "ee", {"op": "convolution_continuous", "f": "exp(-2*t)", "g": "1", "t": 1},
       lambda d: abs(d["conv_at_t"] - (1 - math.exp(-2)) / 2) < 1e-5,
       "解析对照已在内核 checks")
run_ok("convolution_continuous：f=t,g=t,t=2 → t³/6=4/3",
       "ee", {"op": "convolution_continuous", "f": "t", "g": "t", "t": 2},
       lambda d: abs(d["conv_at_t"] - 4.0 / 3.0) < 1e-5)
run_err("convolution_continuous：t≤t_min",
        "ee", {"op": "convolution_continuous", "f": "t", "g": "1", "t": 0}, "必须大于")

run_ok("stability_routh：s³+2s²+3s+1 稳定（0 变化）",
       "ee", {"op": "stability_routh", "coeffs": [1, 2, 3, 1]},
       lambda d: d["sign_changes"] == 0 and d["stable"])
run_ok("stability_routh：s³+2s²+3s+9 → 2 个右半平面根",
       "ee", {"op": "stability_routh", "coeffs": [1, 2, 3, 9]},
       lambda d: d["sign_changes"] == 2 and d["rhp_roots"] == 2)
run_ok("stability_routh：s⁴+5s²+4 全零行 → 临界（根 ±j/±2j），stable=false（必修回归）",
       "ee", {"op": "stability_routh", "coeffs": [1, 0, 5, 0, 4]},
       lambda d: d["stable"] is False and d["marginal"] is True
       and d["on_axis_roots"] == 4 and d["rhp_roots"] == 0)
run_ok("stability_routh：s³+8 首列 ε 替代 → 变化数 2=RHP 2、stable=false（必修回归）",
       "ee", {"op": "stability_routh", "coeffs": [1, 0, 0, 8]},
       lambda d: d["sign_changes"] == 2 and d["rhp_roots"] == 2
       and d["stable"] is False and d["marginal"] is True)
run_ok("stability_routh：s²−1 全零行+对称根在右半平面 → 变化数 1=RHP 1、marginal=false（B2 返单回归）",
       "ee", {"op": "stability_routh", "coeffs": [1, 0, -1]},
       lambda d: d["sign_changes"] == 1 and d["rhp_roots"] == 1
       and d["stable"] is False and d["marginal"] is False
       and d["first_col"] == [1.0, 2.0, -1.0])
run_ok("stability_routh：s³+s²+s+K 临界 K=1（扫描 vs 解析）",
       "ee", {"op": "stability_routh", "coeffs": [1, 1, 1, "k"], "k_max": 10},
       lambda d: abs(d["k_crit"] - 1.0) < 1e-5
       and abs(d["k_crit_analytic"] - 1.0) < 1e-9)
run_err("stability_routh：前导零",
        "ee", {"op": "stability_routh", "coeffs": [0, 1, 2]}, "前导零")

run_ok("parseval：x=[1,2,3,4] → 时域能量=频域能量=30",
       "ee", {"op": "parseval", "x": [1, 2, 3, 4]},
       lambda d: abs(d["energy_time"] - 30) < 1e-9 and abs(d["energy_freq"] - 30) < 1e-9)
run_ok("parseval：连续 e^{-t} 在 [0,10] → E≈0.5",
       "ee", {"op": "parseval", "mode": "continuous", "f": "exp(-t)",
              "t_min": 0, "t_max": 10},
       lambda d: abs(d["energy_time_num"] - 0.5) < 1e-3)
run_err("parseval：全零序列",
        "ee", {"op": "parseval", "x": [0, 0, 0]}, "全为 0")

# ------------------------------------------------------------------ em
run_ok("dipole_radiation：I=1A,l=0.01m,f=300MHz,r=10m → Eθ≈0.1885、Rr≈0.079Ω",
       "em", {"op": "dipole_radiation", "i": 1, "l": 0.01, "f": 3e8, "r": 10},
       lambda d: abs(d["e_theta_v_m"] - 0.18849555921538763) < 1e-9
       and abs(d["r_rad_ohm"] - 0.0790114958883137) < 1e-9
       and abs(d["p_rad_w"] - 0.03950574794415685) < 1e-9)
run_err("dipole_radiation：l=λ/2 超出短偶极子适用区",
        "em", {"op": "dipole_radiation", "i": 1, "l": 0.5, "f": 3e8, "r": 10}, "模型失效")

run_ok("image_method：q=1nC,h=0.1m → F=q²/(16πε0h²)≈2.247e-7N",
       "em", {"op": "image_method", "q": 1e-9, "h": 0.1, "rho": 0.1, "z": 0.05},
       lambda d: abs(d["force_n"] - 2.2468879468420442e-7) < 1e-16
       and abs(d["e_rho_v_m"] - 489.70003316097353) < 1e-6)
run_err("image_method：z<0 无定义",
        "em", {"op": "image_method", "q": 1e-9, "h": 0.1, "rho": 0.1, "z": -0.1}, "必须 ≥0")

run_ok("antenna_gain：half → D=1.641（2.151dBi）",
       "em", {"op": "antenna_gain", "kind": "dipole_half", "f": 3e8},
       lambda d: abs(d["d_directivity"] - 1.641) < 1e-9
       and abs(d["g_dbi"] - 2.1510858105309323) < 1e-9)
run_ok("antenna_gain：paraboloid d=1m,η=0.65,f=10GHz → D=0.65(π/0.03)²",
       "em", {"op": "antenna_gain", "kind": "paraboloid", "f": 1e10, "d_m": 1, "eta_ap": 0.65},
       lambda d: abs(d["d_directivity"] - 7137.9203285644235) < 1e-6)
run_err("antenna_gain：paraboloid 缺 eta_ap",
        "em", {"op": "antenna_gain", "kind": "paraboloid", "f": 3e8, "d_m": 1}, "需要 eta_ap")

run_ok("cavity：TE_101 a=2cm,b=1cm,d=3cm → f≈9.0076GHz；铜腔 Q≈6.7e3",
       "em", {"op": "cavity", "a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 1,
              "sigma": 5.8e7},
       lambda d: abs(d["f_mnp_hz"] - 9007642327.636538) < 1e-3
       and 5000 < d["q_c"] < 8000)
run_err("cavity：TM_mnp 要求 m,n≥1",
        "em", {"op": "cavity", "a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 1,
               "kind": "tm"}, "TM_mnp")
run_err("cavity：p≥1",
        "em", {"op": "cavity", "a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 0},
        "必须 ≥1")

# ------------------------------------------------------------------ comm
run_ok("alaw：A=87.56 小信号斜率≈16.0（+24.08dB）；μ=255 → 45.99（+33.25dB）",
       "comm", {"op": "alaw", "kind": "a", "x": [0, 0.25, 0.5, 1.0], "n_bits": 8},
       lambda d: abs(d["slope_small"] - 16.00051379219968) < 1e-9
       and abs(d["sqnr_pcm_db"] - 49.92) < 1e-9)
run_ok("alaw：μ=255 斜率",
       "comm", {"op": "alaw", "kind": "mu", "x": 0.5},
       lambda d: abs(d["slope_small"] - 255 / math.log(256)) < 1e-9)
run_err("alaw：|x|>1 拒绝",
        "comm", {"op": "alaw", "x": 1.2}, "|x|≤1")

run_ok("equalizer：ZF h=[1,0.5] n=3 δ=1 → 主瓣≈0.9529、ISI 比≈0.198",
       "comm", {"op": "equalizer", "h": [1, 0.5], "n_taps": 3, "delta": 1},
       lambda d: abs(d["main_tap"] - 0.952941176470588) < 1e-9
       and abs(d["isi_max_ratio"] - 0.19753086419753094) < 1e-9)
run_err("equalizer：信道全零",
        "comm", {"op": "equalizer", "h": [0, 0, 0]}, "全零")

run_ok("sync：θ=30° → Pe=Q(√2·cos30°)=0.1103（理想 0.0786）",
       "comm", {"op": "sync", "kind": "carrier", "eb_n0_db": 0, "theta_deg": 30},
       lambda d: abs(d["pe_degraded"] - 0.11033568095992338) < 1e-9
       and abs(d["pe_ideal"] - 0.07864960352514255) < 1e-12)
run_ok("sync：σ=5° 抖动数值积分 → Pe 单调不劣于理想",
       "comm", {"op": "sync", "kind": "carrier", "eb_n0_db": 0, "sigma_theta_deg": 5},
       lambda d: d["pe_degraded"] >= d["pe_ideal"] - 1e-12)
run_ok("sync：timing τ=0.25,α=0.5 → ISI 与眼图收缩如实输出",
       "comm", {"op": "sync", "kind": "timing", "eb_n0_db": 9.6, "tau_over_t": 0.25,
                "alpha": 0.5},
       lambda d: d["isi_peak_ratio"] > 0 and d["sample_ratio"] < 1)
run_err("sync：kind 非法",
        "comm", {"op": "sync", "kind": "frame", "eb_n0_db": 9.6},
        "只支持 carrier / timing")

run_ok("spread_spectrum：Gp=100=20dB、容限 10dB",
       "comm", {"op": "spread_spectrum", "chip_rate_mhz": 100, "rb_kbps": 1000,
                "snr_req_db": 10},
       lambda d: abs(d["gp"] - 100) < 1e-9 and abs(d["gp_db"] - 20) < 1e-9
       and abs(d["jamming_margin_db"] - 10) < 1e-9)
run_ok("spread_spectrum：15 位 m 序列旁瓣 −1（循环自相关）",
       "comm", {"op": "spread_spectrum", "chip_rate_mhz": 100, "rb_kbps": 1000,
                "code": [1, -1, -1, -1, 1, 1, 1, 1, -1, 1, -1, 1, 1, -1, -1], "offset": 1},
       lambda d: abs(d["despread"] + 1) < 1e-9)
run_err("spread_spectrum：码片率不高于比特率",
        "comm", {"op": "spread_spectrum", "chip_rate_mhz": 0.5, "rb_kbps": 1000}, "不是扩频")

run_ok("msk_ofdm：MSK Tb=1ms → Δf=250Hz、h=0.5",
       "comm", {"op": "msk_ofdm", "kind": "msk", "tb": 1e-3, "bits": [1, 0, 1, 1]},
       lambda d: abs(d["df_hz"] - 250) < 1e-9 and abs(d["h_mod"] - 0.5) < 1e-12)
run_ok("msk_ofdm：OFDM T_u=0.1ms、CP=0.02ms → Δf=10kHz、开销 20%",
       "comm", {"op": "msk_ofdm", "kind": "ofdm", "n_sub": 64, "t_u": 1e-4, "t_cp": 2e-5,
                "k_bits": 2},
       lambda d: abs(d["df_hz"] - 10000) < 1e-9 and abs(d["cp_overhead"] - 0.2) < 1e-12)
run_err("msk_ofdm：kind 非法",
        "comm", {"op": "msk_ofdm", "kind": "psk"}, "只支持 msk / ofdm")

run_ok("fdm_tdm：FDM SSB n=12,b=4k,g=0.6k → B=n·b+(n−1)g=54.6k",
       "comm", {"op": "fdm_tdm", "kind": "fdm", "n": 12, "b_hz": 4000, "guard_hz": 600},
       lambda d: abs(d["bw_total_hz"] - 54600) < 1e-6 * 54600)
run_ok("fdm_tdm：TDM n=24,k=8,125µs,同步 8 → Rb=1.6Mbps",
       "comm", {"op": "fdm_tdm", "kind": "tdm", "n": 24, "k_bits": 8, "t_frame": 125e-6,
                "sync_bits": 8},
       lambda d: abs(d["rb_total_bps"] - 1600000) < 1e-9)
run_err("fdm_tdm：kind 非法",
        "comm", {"op": "fdm_tdm", "kind": "cdm", "n": 4, "b_hz": 4000},
        "只支持 fdm / tdm")

# ------------------------------------------------------------------ dsp
run_ok("window_compare：五窗旁瓣 ≈ 教材值（boxcar −13.3/hann −31.5/hamming −42.7/blackman −58.1）",
       "dsp", {"op": "window_compare"},
       lambda d: abs(d["table"]["boxcar"]["sidelobe_db"] + 13.3967) < 0.3
       and abs(d["table"]["hann"]["sidelobe_db"] + 31.47) < 0.5
       and abs(d["table"]["hamming"]["sidelobe_db"] + 42.67) < 0.5
       and abs(d["table"]["blackman"]["sidelobe_db"] + 58.11) < 0.5)
run_err("window_compare：未知窗名",
        "dsp", {"op": "window_compare", "windows": ["bartlett"]}, "未知窗名")

run_ok("frequency_sampling：N=17 低通 → 采样点回查精确、h 对称、中心样值=14/17",
       "dsp", {"op": "frequency_sampling",
               "h_mag": [1, 1, 1, 1, 1, 1, 1, 0.5, 0, 0, 0, 0, 0, 0, 0, 0, 0],
               "passband_bins": 7},
       lambda d: abs(d["h_taps"][8] - 0.8235294117647058) < 1e-9)
run_ok("frequency_sampling：N=16 偶数 Type II（Nyquist 样值=0）→ 实对称、中心两样值=0.610187",
       "dsp", {"op": "frequency_sampling", "h_mag": [1.0] * 7 + [0.0] * 9, "passband_bins": 7},
       lambda d: abs(d["h_taps"][7] - 0.6101868589735376) < 1e-9
       and abs(d["h_taps"][8] - d["h_taps"][7]) < 1e-12
       and max(abs(a - b) for a, b in zip(d["h_taps"], d["h_taps"][::-1])) < 1e-12)
run_err("frequency_sampling：N 偶数 Type II 但 Nyquist 样值非零 → 拒绝",
        "dsp", {"op": "frequency_sampling", "h_mag": [1.0] * 9 + [0.0] * 7}, "必须为 0")

run_ok("quantization_error：vp=1,n=8 → q=0.0078125、SQNR=49.92、数值演示 ≤5% 偏差",
       "dsp", {"op": "quantization_error", "vp": 1, "n_bits": 8, "fin_hz": 1000,
               "fs_hz": 8000},
       lambda d: abs(d["q_step_v"] - 0.0078125) < 1e-12
       and abs(d["sqnr_db"] - 49.92) < 1e-9)
run_err("quantization_error：n_bits=0",
        "dsp", {"op": "quantization_error", "vp": 1, "n_bits": 0}, "应在 [1,24]")

run_ok("circular_conv：x=[1,2,3,4],h=[1,1,1],N=6 → 循环=线性 [1,3,6,9,7,4]",
       "dsp", {"op": "circular_conv", "x": [1, 2, 3, 4], "h": [1, 1, 1], "n_out": 6},
       lambda d: d["y_circ"] == [1.0, 3.0, 6.0, 9.0, 7.0, 4.0])
run_ok("circular_conv：N=3 < L=4 → 如实报告混叠（y=[4,3,5]）",
       "dsp", {"op": "circular_conv", "x": [1, 2, 3], "h": [1, 1]},
       lambda d: d["y_circ"] == [4.0, 3.0, 5.0],
       "混叠 warning 在内核侧")
run_err("circular_conv：空数组",
        "dsp", {"op": "circular_conv", "x": [], "h": [1]}, "缺少必需参数")

# ------------------------------------------------------------------ 汇总
print("=" * 70)
print("B1 专项自测（19 op）：共 %d 项检查，失败 %d 项" % (CHECKS, len(FAILURES)))
for f in FAILURES:
    print("  失败：%s" % f)
sys.exit(1 if FAILURES else 0)
