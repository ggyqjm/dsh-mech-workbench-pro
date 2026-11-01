# -*- coding: utf-8 -*-
"""反壳专项扫描（裁决：不进 run_all；每批必跑、单独交原始日志）。

对清单内每个 op 做：
1) 敏感性：两组不同输入 → 输出数值必须随输入变化（打印两组输入→两组输出数值对照）；
2) 边界：0/负数/超范围/缺参 → ok=false + 可读中文 error（说清哪个参数、什么范围），
   或"正确降级 + warning"（打印输入/期望/实际/error 原文对照）。

本脚本只 print，日志由 shell 重定向落盘（Windows GBK 控制台坑：不要直接读控制台）。
跑法：python tools/anti_shell_sweep.py --batch B1
退出码：全过 0；任一敏感性/边界不合格 1。
"""
import argparse
import difflib
import json
import os
import subprocess
import sys

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN = os.path.dirname(HERE)
SCRIPTS = os.path.join(PLUGIN, "scripts")


def _run(kernel, spec):
    """跑一个 op；stdout 必须是单个 JSON。spec 若缺 op 键，由调用方补齐。"""
    payload = json.dumps(spec, ensure_ascii=False)
    exe = sys.executable
    proc = subprocess.run([exe, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=300)
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def _with_op(op_name, spec):
    """op 名形如 kernel:op；给 spec 拼上内核内的裸 op 名。"""
    full = dict(spec)
    if "op" not in full:
        full["op"] = op_name.split(":", 1)[1]
    return full


def _num_leaves(obj, prefix=""):
    """展平出所有数值叶子：{路径: 值}。"""
    out = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(_num_leaves(v, prefix + "." + str(k) if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(_num_leaves(v, "%s[%d]" % (prefix, i)))
    elif isinstance(obj, bool):
        pass
    elif isinstance(obj, (int, float)):
        out[prefix] = float(obj)
    return out


# ---------------------------------------------------------------------------
# B1 批次（19 op）：每组 [敏感输入A, 敏感输入B, (边界输入, 期望要点), (边界输入2, 期望要点2)]
# 期望要点 = error 里必须出现的子串（可读中文判据）。
# ---------------------------------------------------------------------------
BATCHES = {
    "B1": [
        ("ee:mutual_inductance", "ee",
         [{"l1": 0.1, "l2": 0.4, "k": 0.5, "f_hz": 50, "i1": 1.0},
          {"l1": 0.2, "l2": 0.4, "k": 0.5, "f_hz": 50, "i1": 1.0}],
         [{"k": 1.2, "l1": 0.1, "l2": 0.4}, "[0,1]"],
         [{"l1": 0.1, "l2": 0.4}, "至少给一个"]),
        ("ee:nonsinusoidal_rms", "ee",
         [{"harmonics": [{"n": 1, "amp": 1}, {"n": 3, "amp": 0.3}]},
          {"harmonics": [{"n": 1, "amp": 2}, {"n": 3, "amp": 0.3}]}],
         [{"harmonics": [{"n": 2, "amp": 1}]}, "缺少基波"],
         [{"harmonics": []}, "非空数组"]),
        ("ee:convolution_continuous", "ee",
         [{"f": "exp(-2*t)", "g": "1", "t": 1},
          {"f": "exp(-2*t)", "g": "1", "t": 2}],
         [{"f": "t", "g": "1", "t": 0}, "必须大于"],
         [{"g": "1", "t": 1}, "需要 f 与 g"]),
        ("ee:stability_routh", "ee",
         [{"coeffs": [1, 2, 3, 1]},
          {"coeffs": [1, 2, 3, 9]}],
         [{"coeffs": [0, 1, 2]}, "前导零"],
         [{"coeffs": [1]}, "长度≥2"]),
        ("ee:parseval", "ee",
         [{"x": [1, 2, 3, 4]},
          {"x": [1, 2, 3, 8]}],
         [{"x": [0, 0, 0]}, "全为 0"],
         [{"mode": "wavelet", "x": [1]}, "只支持"]),
        ("em:dipole_radiation", "em",
         [{"i": 1, "l": 0.01, "f": 3e8, "r": 10},
          {"i": 2, "l": 0.01, "f": 3e8, "r": 10}],
         [{"i": 1, "l": 0.5, "f": 3e8, "r": 10}, "模型失效"],
         [{"i": 1, "l": 0.01, "f": 0, "r": 10}, "必须 > 0"]),
        ("em:image_method", "em",
         [{"q": 1e-9, "h": 0.1, "rho": 0.1, "z": 0.05},
          {"q": 1e-9, "h": 0.2, "rho": 0.1, "z": 0.05}],
         [{"q": 1e-9, "h": 0.1, "rho": 0.1, "z": -0.1}, "必须 ≥0"],
         [{"q": 0, "h": 0.1, "rho": 0.1, "z": 0.05}, "无场可算"]),
        ("em:antenna_gain", "em",
         [{"kind": "dipole_half", "f": 3e8},
          {"kind": "dipole_half", "f": 6e8}],
         [{"kind": "yagi", "f": 3e8}, "只支持"],
         [{"kind": "paraboloid", "f": 3e8, "d_m": 1}, "需要 eta_ap"]),
        ("em:cavity", "em",
         [{"a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 1, "sigma": 5.8e7},
          {"a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 2, "sigma": 5.8e7}],
         [{"a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 1, "kind": "tm"}, "TM_mnp"],
         [{"a": 0.02, "b": 0.01, "d": 0.03, "m": 1, "n": 0, "p": 0}, "必须 ≥1"]),
        ("comm:alaw", "comm",
         [{"kind": "a", "x": [0.5], "n_bits": 8},
          {"kind": "a", "x": [0.9], "n_bits": 8}],
         [{"kind": "a", "x": 1.2}, "|x|≤1"],
         [{"kind": "a", "x": 0.5, "a": 0.5}, "a>1"]),
        ("comm:equalizer", "comm",
         [{"h": [1, 0.5], "n_taps": 3, "delta": 1},
          {"h": [1, 0.2], "n_taps": 3, "delta": 1}],
         [{"h": [0, 0, 0]}, "全零"],
         [{"h": [1, 0.5], "n_taps": 2, "delta": 99}, "应在 [0"]),
        ("comm:sync", "comm",
         [{"kind": "carrier", "eb_n0_db": 9.6, "sigma_theta_deg": 5},
          {"kind": "carrier", "eb_n0_db": 9.6, "sigma_theta_deg": 10}],
         [{"kind": "frame", "eb_n0_db": 9.6}, "只支持 carrier / timing"],
         [{"kind": "carrier", "sigma_theta_deg": 5}, "缺少必需参数"]),
        ("comm:spread_spectrum", "comm",
         [{"chip_rate_mhz": 100, "rb_kbps": 1000, "snr_req_db": 10},
          {"chip_rate_mhz": 200, "rb_kbps": 1000, "snr_req_db": 10}],
         [{"chip_rate_mhz": 0.5, "rb_kbps": 1000}, "不是扩频"],
         [{"chip_rate_mhz": 100, "rb_kbps": 1000, "code": [1, 0.5, 1]}, "不是 ±1"]),
        ("comm:msk_ofdm", "comm",
         [{"kind": "ofdm", "n_sub": 64, "t_u": 1e-4, "t_cp": 2e-5, "k_bits": 2},
          {"kind": "ofdm", "n_sub": 64, "t_u": 1e-4, "t_cp": 4e-5, "k_bits": 2}],
         [{"kind": "psk"}, "只支持 msk / ofdm"],
         [{"kind": "ofdm", "n_sub": 64, "t_u": 1e-4}, "需要 t_cp"]),
        ("comm:fdm_tdm", "comm",
         [{"kind": "tdm", "n": 24, "k_bits": 8, "t_frame": 125e-6, "sync_bits": 8},
          {"kind": "tdm", "n": 30, "k_bits": 8, "t_frame": 125e-6, "sync_bits": 8}],
         [{"kind": "cdm", "n": 4, "b_hz": 4000}, "只支持 fdm / tdm"],
         [{"kind": "tdm", "n": 24, "k_bits": 0, "t_frame": 125e-6}, "应在 [1,64]"]),
        ("dsp:window_compare", "dsp",
         [{"n": 1024},
          {"n": 512}],
         [{"n": 32}, "应在 [64"],
         [{"windows": ["bartlett"]}, "未知窗名"]),
        ("dsp:frequency_sampling", "dsp",
         [{"h_mag": [1, 1, 1, 1, 1, 1, 1, 0.5, 0, 0, 0, 0, 0, 0, 0, 0, 0], "passband_bins": 7},
          {"h_mag": [0.8, 0.8, 0.8, 0.8, 0.8, 0.8, 0.8, 0.4, 0, 0, 0, 0, 0, 0, 0, 0, 0],
           "passband_bins": 7}],
         [{"h_mag": [1.0] * 8 + [0.0] * 8}, "N 为奇数"],
         [{"h_mag": [1] * 8 + [-0.5]}, "≥0 的有限数"]),
        ("dsp:quantization_error", "dsp",
         [{"vp": 1, "n_bits": 8, "fin_hz": 1000, "fs_hz": 8000},
          {"vp": 1, "n_bits": 10, "fin_hz": 1000, "fs_hz": 8000}],
         [{"vp": 1, "n_bits": 0}, "应在 [1,24]"],
         [{"vp": 0, "n_bits": 8}, "必须 > 0"]),
        ("dsp:circular_conv", "dsp",
         [{"x": [1, 2, 3, 4], "h": [1, 1, 1], "n_out": 6},
          {"x": [2, 2, 3, 4], "h": [1, 1, 1], "n_out": 6}],
         [{"x": [], "h": [1]}, "缺少必需参数"],
         [{"x": [1, 2, 3], "h": [1], "n_out": 2}, "不能小于"]),
    ],
    # ------------------------------------------------------------------
    # B2 批次（14 op）：半导体物理/器件/工艺；结构同 B1。
    # ------------------------------------------------------------------
    "B2": [
        ("semi:conductivity", "semi",
         [{"material": "Si", "T": 300, "nd": 1e15, "t2": 350},
          {"material": "Si", "T": 300, "nd": 1e16, "t2": 350}],
         [{"material": "Si", "T": 300}, "至少给一个"],
         [{"material": "Cu", "T": 300, "nd": 1e15}, "没有能带"]),
        ("semi:diffusion_current", "semi",
         [{"kind": "n", "material": "Si", "T": 300, "profile": "linear",
           "n1": 1e16, "n2": 1e15, "dx_cm": 1e-4},
          {"kind": "n", "material": "Si", "T": 300, "profile": "linear",
           "n1": 1e17, "n2": 1e15, "dx_cm": 1e-4}],
         [{"kind": "n", "material": "Si", "T": 300}, "需要浓度梯度"],
         [{"kind": "n", "material": "Si", "T": 300, "n1": 1e16, "n2": 1e16,
           "dx_cm": 1e-4}, "无扩散电流"]),
        ("semi:lifetime", "semi",
         [{"kind": "n", "material": "Si", "T": 300, "na": 1e16, "tn": 1e-6,
           "s_surf": 100, "w_cm": 0.05},
          {"kind": "n", "material": "Si", "T": 300, "na": 1e16, "tn": 5e-6,
           "s_surf": 100, "w_cm": 0.05}],
         [{"kind": "x", "tn": 1e-6, "na": 1e16}, "只支持 n / p"],
         [{"kind": "n", "material": "Si", "T": 300, "na": 1e16}, "需要寿命参数"]),
        ("semi:fermi_temperature", "semi",
         [{"material": "Si", "nd": 1e16, "T": 300, "t2": 400},
          {"material": "Si", "nd": 1e17, "T": 300, "t2": 400}],
         [{"material": "Si", "T": 300}, "至少一个非零"],
         [{"material": "Si", "T": 300, "nd": 1e16, "t2": 0}, "必须 > 0"]),
        ("semi:gummel", "semi",
         [{"ne": 1e19, "we_um": 1.0, "nb": 1e17, "wb_um": 0.5,
           "material": "Si", "T": 300},
          {"ne": 1e19, "we_um": 2.0, "nb": 1e17, "wb_um": 0.5,
           "material": "Si", "T": 300}],
         [{"ne": 1e19, "nb": 1e17, "we_um": 1.0}, "需要 we"],
         [{"ne": 0, "we_um": 1.0, "nb": 1e17, "wb_um": 0.5}, "必须 > 0"]),
        ("semi:early_voltage", "semi",
         [{"mode": "two_point", "vce1": 1, "ic1": 1.05e-3, "vce2": 5,
           "ic2": 1.13e-3, "ic_a": 1.13e-3},
          {"mode": "two_point", "vce1": 1, "ic1": 1.1e-3, "vce2": 5,
           "ic2": 1.5e-3, "ic_a": 1.5e-3}],
         [{"mode": "two_point", "vce1": 5, "ic1": 1e-3, "vce2": 1,
           "ic2": 1.1e-3}, "vce2 > vce1"],
         [{"mode": "two_point", "vce1": 1, "ic1": 1e-3, "vce2": 5,
           "ic2": 1e-3}, "Early"]),
        ("semi:clm", "semi",
         [{"lambda": 0.02, "kn": 1e-3, "wl": 10, "vov": 0.3, "vds": 2},
          {"lambda": 0.05, "kn": 1e-3, "wl": 10, "vov": 0.3, "vds": 2}],
         [{"lambda": -0.02, "id_a": 1e-4}, "必须 > 0"],
         [{"kn": 1e-3, "wl": 10, "vov": 0.3}, "缺少必需参数"]),
        ("semi:dibl", "semi",
         [{"vth_vds1": 0.42, "vth_vds2": 0.40, "vds1": 0.1, "vds2": 1.8},
          {"vth_vds1": 0.42, "vth_vds2": 0.36, "vds1": 0.1, "vds2": 1.8}],
         [{"vds1": 1.8, "vds2": 0.1, "vth_vds1": 0.4, "vth_vds2": 0.42},
          "vds2 > vds1"],
         [{"vth_vds1": 0.4}, "至少一个"]),
        ("semi:mos_cv", "semi",
         [{"tox_nm": 10, "na": 1e16, "vfb": -0.9, "n_points": 41},
          {"tox_nm": 20, "na": 1e16, "vfb": -0.9, "n_points": 41}],
         [{"na": 1e16, "vfb": -0.9}, "tox_nm"],
         [{"tox_nm": 10, "na": 1e16}, "vfb"]),
        ("process:epitaxy", "process",
         [{"rate_um_min": 1.0, "t_min": 10, "n_s": 1e19, "n_epi": 1e15,
           "d_cm2_s": 3e-15, "t_diff_min": 10},
          {"rate_um_min": 1.0, "t_min": 20, "n_s": 1e19, "n_epi": 1e15,
           "d_cm2_s": 3e-15, "t_diff_min": 10}],
         [{"t_min": 10, "n_s": 1e19, "n_epi": 1e15, "d_cm2_s": 3e-15},
          "rate_um_min"],
         [{"rate_um_min": 1.0, "t_min": 10, "n_s": 1e15, "n_epi": 2e15,
           "d_cm2_s": 3e-15}, "必须大于"]),
        ("process:ald", "process",
         [{"gpc_max_nm": 0.12, "dose": 2.0, "sat_dose": 1.0, "cycles": 500},
          {"gpc_max_nm": 0.12, "dose": 2.0, "sat_dose": 1.0, "cycles": 1000}],
         [{"cycles": 0, "gpc_nm": 0.11}, "必须 > 0"],
         [{"cycles": 100}, "需要 gpc_nm"]),
        ("process:metallization", "process",
         [{"length_um": 100, "width_nm": 100, "thickness_nm": 300,
           "spacing_nm": 100, "barrier_nm": 5, "j_ma_cm2": 1.0, "t_c": 105},
          {"length_um": 200, "width_nm": 100, "thickness_nm": 300,
           "spacing_nm": 100, "barrier_nm": 5, "j_ma_cm2": 1.0, "t_c": 105}],
         [{"length_um": 100, "width_nm": 100, "thickness_nm": 300,
           "spacing_nm": 100, "barrier_nm": 60}, "吃光"],
         [{"length_um": 100, "width_nm": 100, "thickness_nm": 300,
           "spacing_nm": 100, "j_ma_cm2": 1.0}, "要么都给"]),
        ("process:cmos_flow", "process",
         [{"variant": "nwell"},
          {"variant": "twinwell"}],
         [{"variant": "bulk"}, "只支持 nwell / twinwell"],
         [{"variant": "nwell", "steps": []}, "steps"]),
        ("process:mask", "process",
         [{"wavelength_nm": 193, "na": 1.35, "feature_nm": 45,
           "sigma_a_nm": 2.0, "sigma_b_nm": 1.5, "overlay_layers": 3,
           "variant": "nwell", "n_metal": 3},
          {"wavelength_nm": 248, "na": 1.35, "feature_nm": 45,
           "sigma_a_nm": 2.0, "sigma_b_nm": 1.5, "overlay_layers": 3,
           "variant": "nwell", "n_metal": 3}],
         [{"wavelength_nm": 193, "na": 1.35}, "feature_nm"],
         [{"wavelength_nm": 193, "na": 0, "feature_nm": 45}, "必须 > 0"]),
    ],
    # ------------------------------------------------------------------
    # B3 批次（16 op）：模拟/数字/IC；结构同 B1/B2。
    # ------------------------------------------------------------------
    "B3": [
        ("analog:diff_amp_cmrr", "analog",
         [{"iss": 2e-4, "kn": 1e-4, "wl": 20, "lambda": 0.02, "ro_tail": 1e6},
          {"iss": 2e-4, "kn": 1e-4, "wl": 20, "lambda": 0.02, "ro_tail": 1e7}],
         [{"iss": 2e-4, "kn": 1e-4, "wl": 20}, "ro_tail"],
         [{"iss": 2e-4, "kn": 1e-4, "wl": 20, "lambda": 0, "ro_tail": 1e6},
          "lambda 必须 > 0"]),
        ("analog:schmitt", "analog",
         [{"r1": 1e4, "r2": 2e4, "vom": 12.0},
          {"r1": 1e4, "r2": 2e4, "vom": 15.0}],
         [{"r1": 1e4, "vom": 12.0}, "r2"],
         [{"r1": 1e4, "r2": 2e4, "vom": 0}, "必须 > 0"]),
        ("analog:barkhausen", "analog",
         [{"kind": "wien", "r": 1000, "c": 15.9e-9, "a": 3.2},
          {"kind": "wien", "r": 2000, "c": 15.9e-9, "a": 3.2}],
         [{"kind": "lc", "r": 1000, "c": 15.9e-9, "a": 3.2}, "只支持 wien / direct"],
         [{"kind": "wien", "r": 1000}, "c"]),
        ("digital:adc_dac", "digital",
         [{"n_bits": 12, "vref": 2.5, "f_clk": 1e7},
          {"n_bits": 8, "vref": 2.5, "f_clk": 1e7}],
         [{"n_bits": 0, "vref": 2.5}, "应为 [1,24]"],
         [{"vref": 2.5}, "n_bits"]),
        ("digital:memory_size", "digital",
         [{"depth": 64, "width": 4},
          {"depth": 1024, "width": 8}],
         [{"depth": 0, "width": 4}, "depth"],
         [{"depth": 64}, "width"]),
        ("digital:level_interface", "digital",
         [{"driver": "ttl5v", "receiver": "cmos5v"},
          {"driver": "lvcmos33", "receiver": "lvcmos33"}],
         [{"driver": "ecl", "receiver": "cmos5v"}, "driver 只支持"],
         [{"driver": "ttl5v"}, "receiver"]),
        ("digital:encoder_decoder", "digital",
         [{"mode": "encoder", "inputs": [0, 0, 1, 0, 0, 0, 1, 0]},
          {"mode": "encoder", "inputs": [1, 0, 0, 0, 0, 0, 0, 0]}],
         [{"mode": "encoder", "inputs": [0, 1, 2]}, "长度 8"],
         [{"mode": "decoder", "in_bits": 9}, "应在 [1,8]"]),
        ("ic:single_stage", "ic",
         [{"kind": "cs", "kn": 1e-4, "wl": 10, "vov": 0.2, "lambda": 0.05},
          {"kind": "cs", "kn": 1e-4, "wl": 10, "vov": 0.3, "lambda": 0.05}],
         [{"kind": "cs", "kn": 1e-4, "wl": 10, "vov": 0.2, "lambda": 0}, "必须 > 0"],
         [{"kind": "source_follower", "kn": 1e-4, "wl": 10, "vov": 0.2,
           "lambda": 0.05}, "只支持"]),
        ("ic:miller_comp", "ic",
         [{"gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12, "cl": 2e-12, "i_tail": 2e-5},
          {"gm1": 1e-3, "gm2": 2e-3, "cc": 2e-12, "cl": 2e-12, "i_tail": 2e-5}],
         [{"gm1": 1e-3, "gm2": 2e-3, "cc": 1e-12, "cl": 2e-12}, "i_tail"],
         [{"gm1": 1e-3, "gm2": 2e-3, "cc": 0, "cl": 2e-12, "i_tail": 2e-5},
          "必须 > 0"]),
        ("ic:slew_rate", "ic",
         [{"i_tail": 2e-5, "cc": 1e-12, "vstep": 2.0},
          {"i_tail": 4e-5, "cc": 1e-12, "vstep": 2.0}],
         [{"i_tail": 2e-5, "cc": 1e-12}, "vstep"],
         [{"i_tail": 2e-5, "cc": 1e-12, "vstep": 2.0, "beta": 1.5}, "应在 (0,1]"]),
        ("ic:bandgap", "ic",
         [{"n": 8}, {"n": 16}],
         [{"n": 1}, "应在 (1,64]"],
         [{"vbe0": 0.72}, "n"]),
        ("ic:sc_circuit", "ic",
         [{"c_f": 1e-12, "f_clk": 1e6},
          {"c_f": 1e-12, "f_clk": 2e6}],
         [{"c_f": 1e-12}, "f_clk"],
         [{"c_f": -1, "f_clk": 1e6}, "必须 > 0"]),
        ("ic:tg_dynamic", "ic",
         [{"kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 0.4},
          {"kn": 1e-4, "wl": 5, "vdd": 1.2, "vth": 0.4}],
         [{"kn": 1e-4, "wl": 5, "vdd": 1.8, "vth": 2.0}, "应在 (0, VDD)"],
         [{"kn": 1e-4, "wl": 5}, "vdd"]),
        ("ic:low_power", "ic",
         [{"f": 1e9, "c_load": 50e-15, "vdd": 1.0, "alpha": 0.1, "i_leak": 1e-6,
           "i_leak_off": 1e-9, "duty_active": 0.5},
          {"f": 1e9, "c_load": 50e-15, "vdd": 1.0, "alpha": 0.2, "i_leak": 1e-6,
           "i_leak_off": 1e-9, "duty_active": 0.5}],
         [{"f": 1e9, "c_load": 50e-15, "vdd": 1.0, "alpha": 1.5}, "应在 [0,1]"],
         [{"f": 1e9, "c_load": 50e-15, "vdd": 1.0, "i_leak": 1e-6,
           "i_leak_off": 1e-3, "duty_active": 0.5}, "不应更大"]),
        ("ic:dft", "ic",
         [{"n_ff": 2000, "n_gates": 50000, "patterns": 1000, "p_detect": 0.6},
          {"n_ff": 4000, "n_gates": 50000, "patterns": 1000, "p_detect": 0.6}],
         [{"n_ff": 2000, "n_gates": 50000, "patterns": 1000, "p_detect": 1.0},
          "应在 (0,1)"],
         [{"n_ff": 2000}, "n_gates"]),
        ("ic:crosstalk", "ic",
         [{"length_um": 100, "width_nm": 100, "spacing_nm": 100, "h_nm": 200,
           "dv_aggr": 1.0},
          {"length_um": 200, "width_nm": 100, "spacing_nm": 100, "h_nm": 200,
           "dv_aggr": 1.0}],
         [{"length_um": 100, "width_nm": 100, "spacing_nm": 100}, "h_nm"],
         [{"c_coup_f": 2e-14}, "都给"]),
    ],
    # B4 批次（14 op）：射频/高频/单片机；结构同 B1/B2/B3。
    "B4": [
        ("rf:lna_nfmatch", "rf",
         [{"nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 0, "rn_ohm": 10,
           "gamma_s_mag": 0.2, "gamma_s_deg": 0},
          {"nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 0, "rn_ohm": 10,
           "gamma_s_mag": 0.45, "gamma_s_deg": 0}],
         [{"nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 0, "rn_ohm": 10,
           "gamma_s_mag": 1.2}, "应在 [0,1)"],
         [{"nfmin_db": 0.5, "gamma_opt_mag": 0.5, "gamma_opt_deg": 0, "rn_ohm": 0}, "必须 > 0"]),
        ("rf:iip3", "rf",
         [{"p_in_dbm": -10, "p_fund_dbm": -5, "p_im3_dbm": -25},
          {"p_in_dbm": -10, "p_fund_dbm": -8, "p_im3_dbm": -28}],
         [{"p_in_dbm": -10, "p_fund_dbm": -25, "p_im3_dbm": -5}, "应 >0"],
         [{"p_in_dbm": -10}, "或 stages"]),
        ("rf:vco_tuning", "rf",
         [{"l_h": 1e-7, "cj0_f": 2e-11, "m": 0.5, "phi_v": 0.9, "v_min": 0.3, "v_max": 3.0},
          {"l_h": 2e-7, "cj0_f": 2e-11, "m": 0.5, "phi_v": 0.9, "v_min": 0.3, "v_max": 3.0}],
         [{"l_h": 1e-7, "cj0_f": 2e-11, "m": 0.5, "phi_v": 0.9, "v_min": -1, "v_max": 3.0}, "≥0"],
         [{"l_h": 1e-7, "cj0_f": 2e-11, "m": 0, "phi_v": 0.9, "v_min": 0.3, "v_max": 3.0}, ">0"]),
        ("rf:pa_loadline", "rf",
         [{"vcc": 12, "i_max": 1.0, "conduction_angle_deg": 180},
          {"vcc": 12, "i_max": 1.0, "conduction_angle_deg": 120}],
         [{"vcc": 12, "i_max": 1.0, "conduction_angle_deg": 400}, "(0, 360]"],
         [{"vcc": 5, "i_max": 1.0, "conduction_angle_deg": 180, "v_sat": 6}, "必须 < vcc"]),
        ("rf:onchip_inductor", "rf",
         [{"n_turns": 6, "w_um": 5, "s_um": 2, "d_out_um": 200, "freq_hz": 1e9},
          {"n_turns": 8, "w_um": 5, "s_um": 2, "d_out_um": 250, "freq_hz": 1e9}],
         [{"n_turns": 20, "w_um": 5, "s_um": 2, "d_out_um": 200, "freq_hz": 1e9}, "≤0"],
         [{"n_turns": 6, "w_um": 5, "s_um": 2, "d_out_um": 200, "freq_hz": 30e9}, "本模型失效"]),
        ("hf:lc_resonant_amp", "hf",
         [{"l_h": 1e-5, "c_f": 1e-10, "r_s": 5, "gm_s": 0.01},
          {"l_h": 1e-5, "c_f": 1e-10, "r_s": 2, "gm_s": 0.01}],
         [{"l_h": 1e-5, "c_f": 1e-10, "r_s": 5, "gm_s": 0.01, "detune_hz": 1e7},
          "必须小于谐振频率"],
         [{"l_h": 1e-5, "c_f": 1e-10, "r_s": 5, "gm_s": 0}, "必须 > 0"]),
        ("hf:mixer", "hf",
         [{"f_rf_hz": 1e7, "f_lo_hz": 1.55e7, "p_rf_dbm": -20, "p_if_dbm": -23},
          {"f_rf_hz": 1e7, "f_lo_hz": 1.9e7, "p_rf_dbm": -20, "p_if_dbm": -21}],
         [{"f_rf_hz": 1e7, "f_lo_hz": 1e7}, "不构成变频"],
         [{"f_rf_hz": 1e7, "f_lo_hz": 4e6}, "无镜像定义"]),
        ("hf:hf_power_amp", "hf",
         [{"vcc": 24, "i_max": 2.0, "conduction_angle_deg": 120, "v_sat": 1.0},
          {"vcc": 24, "i_max": 2.0, "conduction_angle_deg": 90, "v_sat": 1.0}],
         [{"vcc": 24, "i_max": 2.0, "conduction_angle_deg": 400}, "(0, 360]"],
         [{"vcc": 5, "i_max": 1.0, "conduction_angle_deg": 120, "v_sat": 6}, "必须 < vcc"]),
        ("hf:oscillator", "hf",
         [{"kind": "colpitts", "l_h": 5e-5, "c1_f": 1e-8, "c2_f": 3.9e-8, "gm_s": 0.015,
           "q": 50},
          {"kind": "colpitts", "l_h": 5e-5, "c1_f": 1e-8, "c2_f": 3.9e-8, "gm_s": 0.03,
           "q": 50}],
         [{"kind": "hartley"}, "只支持"],
         [{"kind": "crystal", "fs_hz": 8e6, "cm_f": 1e-10, "c0_f": 3e-12}, "量级不对"]),
        ("mcu:watchdog", "mcu",
         [{"f_clk_hz": 40000, "prescaler": 64, "reload": 624},
          {"f_clk_hz": 40000, "prescaler": 64, "reload": 312}],
         [{"f_clk_hz": 40000, "prescaler": 3, "reload": 100}, "只支持"],
         [{"f_clk_hz": 40000, "prescaler": 4, "reload": 5000}, "[0, 4095]"]),
        ("mcu:lowpower", "mcu",
         [{"variant": "stm32f1", "mode": "stop", "active_ma": 8.0, "t_active_ms": 10,
           "t_period_ms": 10000},
          {"variant": "stm32f1", "mode": "sleep", "active_ma": 8.0, "t_active_ms": 10,
           "t_period_ms": 10000}],
         [{"variant": "stm32f1", "mode": "deep", "active_ma": 8.0, "t_active_ms": 10,
           "t_period_ms": 10000}, "只支持"],
         [{"variant": "stm32f1", "mode": "stop", "active_ma": 1, "t_active_ms": 5,
           "t_period_ms": 1}, "不成立"]),
        ("mcu:memory_map", "mcu",
         [{"region": "sram", "byte_offset": 36, "bit_num": 6},
          {"region": "sram", "byte_offset": 40, "bit_num": 1}],
         [{"region": "sram", "byte_offset": 4, "bit_num": 9}, "[0, 7]"],
         [{"region": "periph", "byte_offset": 1048576, "bit_num": 0}, "[0, 1 MB)"]),
        ("mcu:capture_compare", "mcu",
         [{"mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72, "arr": 999, "ccr": 300},
          {"mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72, "arr": 999, "ccr": 600}],
         [{"mode": "pwm", "f_clk_hz": 72000000, "prescaler": 72, "arr": 99, "ccr": 100},
          "[0, arr=99]"],
         [{"mode": "capture", "f_clk_hz": 72000000, "prescaler": 72, "counts": 0}, "应 ≥1"]),
        ("mcu:adc_impedance", "mcu",
         [{"n_bits": 12, "c_hold_f": 8e-12, "r_source_ohm": 5000},
          {"n_bits": 12, "c_hold_f": 8e-12, "r_source_ohm": 50000}],
         [{"n_bits": 0, "c_hold_f": 8e-12, "r_source_ohm": 100}, "[1, 24]"],
         [{"n_bits": 12, "c_hold_f": 8e-12, "r_source_ohm": 0, "r_switch_ohm": 1000,
           "t_sample_s": 1e-9}, "无解"]),
    ],
}


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument("--batch", default="B1")
    args = parser.parse_args(argv)
    batch = BATCHES.get(args.batch)
    if not batch:
        print("未知批次 %r；可用：%s" % (args.batch, "、".join(BATCHES)))
        return 1
    total = 0
    fails = []
    for op_name, kernel, pair, edge1, edge2 in batch:
        print("=" * 78)
        print("op %s（%s.py）" % (op_name, kernel))
        print("-" * 78)
        results = []
        for tag, spec in (("输入A", pair[0]), ("输入B", pair[1])):
            value = _run(kernel, _with_op(op_name, spec))
            if not value.get("ok"):
                print("[敏感性·%s] 内核报错：%s" % (tag, str(value.get("error"))[:120]))
                fails.append("%s 敏感性(%s)" % (op_name, tag))
                results = None
                break
            leaves = _num_leaves(value.get("data") or {})
            results.append((spec, leaves))
            shown = sorted(leaves.items())[:6]
            print("[敏感性·%s] 输入 %s" % (tag, json.dumps(spec, ensure_ascii=False)[:150]))
            for path, val in shown:
                print("    %-42s = %.10g" % (path, val))
            if len(leaves) > len(shown):
                print("    …（共 %d 个数值字段）" % len(leaves))
        if results is None:
            total += 1
            continue
        a, b = results
        changed = [(k, a[1][k], b[1][k]) for k in a[1]
                   if k in b[1] and abs(b[1][k] - a[1][k]) > 1e-12 * max(1.0, abs(a[1][k]))
                   and not (abs(a[1][k]) < 1e-300 and abs(b[1][k]) < 1e-300)]
        only_b = [k for k in b[1] if k not in a[1]]
        only_a = [k for k in a[1] if k not in b[1]]
        total += 1
        if not changed and not only_a and not only_b:
            print("[敏感性·结论] !! 两组输入输出完全相同 → 判壳")
            fails.append("%s 敏感性" % op_name)
            continue
        # A/B 叶子结构可能不对称（如流程步数不同）：只B有/只A有的字段单独格式化，
        # 不能塞进 "%g" 模板（0.6.x 只在同构数据下工作，B2 cmos_flow 踩爆）
        sample = ["%s %g→%g" % (k, va, vb) for k, va, vb in changed[:4]]
        sample += ["%s 仅B有=%g" % (k, b[1][k]) for k in only_b[:2]]
        sample += ["%s 仅A有=%g" % (k, a[1][k]) for k in only_a[:2]]
        n_changed = len(changed) + len(only_a) + len(only_b)
        print("[敏感性·结论] 变化字段 %d 个：%s%s"
              % (n_changed, "；".join(sample), "…" if n_changed > len(sample) else ""))
        for edge_spec, expect in (edge1, edge2):
            total += 1
            value = _run(kernel, _with_op(op_name, edge_spec))
            ok = value.get("ok")
            err = str(value.get("error") or "")
            warns = value.get("warnings") or []
            print("[边界] 输入 %s" % json.dumps(edge_spec, ensure_ascii=False)[:150])
            print("    期望：ok=false 且 error 提及 %r（或正确降级+warning）" % expect)
            if ok is False:
                hit = expect in err
                print("    实际：ok=false，error=%s" % err[:160])
                close = difflib.get_close_matches(expect, [err], n=1, cutoff=0.3) if not hit else []
                if hit:
                    print("    ✓ 可读中文报错命中期望要点")
                else:
                    print("    !! error 未命中期望要点 %r%s" % (expect, "（近似：%s）" % close[0][:60] if close else ""))
                    fails.append("%s 边界(%r)" % (op_name, expect))
            elif warns:
                print("    实际：ok=true 且 warning=%s" % str(warns[0])[:140])
                print("    ✓ 正确降级 + warning（未静默）")
            else:
                print("    !! 实际：ok=true 且无 warning → 边界被静默吞掉")
                fails.append("%s 边界(%r) 静默" % (op_name, expect))
    print("=" * 78)
    print("反壳扫描 %s：op %d 个、检查 %d 项、失败 %d 项"
          % (args.batch, len(batch), total, len(fails)))
    for f in fails:
        print("  失败：%s" % f)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
