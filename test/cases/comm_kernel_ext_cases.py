#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""通信原理内核扩展回归（v3.8.2+）：

覆盖上一轮通信原理 B 试卷做题暴露的三类能力缺口：
1. pcm(kind=alaw13)：A 律 13 折线 8 位编码/译码（13 段边界、段内码、IC/ID、误差）；
2. digital_mod：2DPSK 差分编码/相位序列、相干+差分译码与差分相干 Pe、基带/已调/第一谱零点带宽；
3. matched_filter(kind=cosine_pulse)：单频余弦脉冲解析能量/峰值 SNR（含 fc 精确积分与未给 fc 的近似告警）。

所有用例走 scripts/comm.py --spec-json 公共入口（与插件工具路径一致），
并断言内核 checks 全绿；数值期望由本文件独立公式复算。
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
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
PY = sys.executable

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-60s %s" % ("PASS" if ok else "FAIL", name, str(note)[:120]))


def run_comm(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run(
        [PY, os.path.join(SCRIPTS, "comm.py"), "--spec-json", payload],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "stdout 不是合法 JSON（%s）" % exc}


def run_ok(name, spec, verify=None):
    value = run_comm(spec)
    if not value.get("ok"):
        check(name, False, "内核报错：%s" % str(value.get("error"))[:110])
        return None
    failed = [c for c in value.get("checks", []) if not c.get("pass")]
    if failed:
        check(name, False, "复核未过：%s" % json.dumps(failed, ensure_ascii=False)[:110])
        return None
    if verify is not None:
        try:
            verdict = verify(value.get("data") or {}, value)
        except Exception as exc:
            check(name, False, "校验抛异常：%s" % exc)
            return None
        if isinstance(verdict, tuple):
            good, note = verdict
        else:
            good, note = bool(verdict), ""
        if not good:
            check(name, False, note)
            return None
        check(name, True, note)
        return value
    check(name, True)
    return value


def run_err(name, spec, expect):
    value = run_comm(spec)
    error = str(value.get("error"))
    check(name, value.get("ok") is False and expect in error and "\n" not in error,
          error[:110])


def near(actual, expect, rel=1e-9):
    return abs(actual - expect) <= rel * max(abs(expect), 1e-300)


# ---------------------------------------------------------------------------
# 1) pcm(kind=alaw13)：A 律 13 折线 8 位编码/译码
# ---------------------------------------------------------------------------
print("=" * 78)
print("1) pcm(kind=alaw13)：A 律 13 折线 8 位编码/译码")
print("=" * 78)


def verify_q6_038(d, value):
    ok = (
        d.get("kind") == "alaw13" and d.get("n_bits") == 8
        and d.get("segments") == 13 and d.get("levels") == 256
        and near(d.get("delta_v", 0), 1.0 / 2048.0)
        and d.get("code") == "11101000"
        and d.get("bits") == [1, 1, 1, 0, 1, 0, 0, 0]
        and d.get("polarity_code") == 1 and d.get("segment_number") == 7
        and d.get("segment_code") == "110" and d.get("intra_code") == "1000"
        and near(d.get("x_delta", 0), 778.24, 1e-9)
        and near(d.get("encoding_level_v", 0), 0.375)
        and near(d.get("encoding_level_delta", 0), 768.0)
        and near(d.get("decoding_level_v", 0), 0.3828125)
        and near(d.get("decoding_level_delta", 0), 784.0)
        and near(d.get("encoding_error_v", 0), 0.005)
        and near(d.get("encoding_error_delta", 0), 10.24)
        and near(d.get("quantization_error_v", 0), -0.0028125)
        and near(d.get("quantization_error_delta", 0), -5.76)
        and near(d.get("quantization_error_abs_delta", 0), 5.76)
        and not value.get("warnings")
    )
    return ok, "code=%s IC=%.6gV/%.0fΔ ID=%.7gV/%.0fΔ Qerr=%.6gΔ" % (
        d.get("code"), d.get("encoding_level_v", 0), d.get("encoding_level_delta", 0),
        d.get("decoding_level_v", 0), d.get("decoding_level_delta", 0),
        d.get("quantization_error_abs_delta", 0))


run_ok("A律13折线·试卷 0.38V → 11101000、IC=0.375V(768Δ)、ID=0.3828125V(784Δ)、误差5.76Δ",
       {"op": "pcm", "kind": "alaw13", "vp": 1, "x": 0.38}, verify_q6_038)


def verify_scaled_vp(d, _value):
    ok = (d.get("code") == "11101000"
          and near(d.get("x_delta", 0), 778.24, 1e-8)
          and near(d.get("encoding_level_v", 0), 1.875)
          and near(d.get("decoding_level_v", 0), 1.9140625)
          and near(d.get("quantization_error_abs_v", 0), 0.0140625)
          and near(d.get("quantization_error_abs_delta", 0), 5.76, 1e-8))
    return ok, "vp=5V 同码组，IC=1.875V，ID=1.9140625V，Qerr=0.0140625V(5.76Δ)"


run_ok("A律13折线·vp=5V 标度不变性：1.9V 仍编 11101000、误差仍 5.76Δ",
       {"op": "pcm", "kind": "alaw13", "vp": 5, "x": 1.9}, verify_scaled_vp)


def verify_neg624(d, value):
    ok = (
        d.get("code") == "01100011" and d.get("polarity_code") == 0
        and d.get("segment_number") == 7 and d.get("segment_code") == "110"
        and d.get("intra_code") == "0011"
        and near(d.get("x_delta", 0), -624.0)
        and near(d.get("encoding_level_delta", 0), -608.0)
        and near(d.get("decoding_level_delta", 0), -624.0)
        and near(d.get("decoding_level_v", 0), -624.0 / 2048.0)
        and near(d.get("quantization_error_v", 1), 0.0)
        and near(d.get("quantization_error_abs_delta", 1), 0.0)
        and not value.get("warnings")
    )
    return ok, "code=%s IC=-608Δ ID=-624Δ Qerr=0" % d.get("code")


run_ok("A律13折线·-624Δ → 01100011、IC=-608Δ、ID=-624Δ（译码无误差）",
       {"op": "pcm", "kind": "alaw13", "vp": 1, "x_delta": -624}, verify_neg624)


def verify_exhaustive(d, _value):
    starts = (0.0, 16.0, 32.0, 64.0, 128.0, 256.0, 512.0, 1024.0)
    steps = (1.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0)
    mags = []
    for idx, (start, step) in enumerate(zip(starts, steps)):
        for k in range(16):
            mags.append((start + (k + 0.5) * step, idx, k, start, step))
    boundary = [(0, 0, 0, 0), (16, 1, 0, 16), (32, 2, 0, 32), (64, 3, 0, 64),
                (128, 4, 0, 128), (256, 5, 0, 256), (512, 6, 0, 512),
                (1024, 7, 0, 1024), (2048, 7, 15, 1984)]
    expected = []
    for val, idx, intra, start, step in mags:
        # 中点区间必属本段，段内码按 floor 自然二进制
        expected.append((val, 1, idx, start, step, intra))
        expected.append((-val, 0, idx, start, step, intra))
    for val, idx, intra, _ic in boundary:
        step = steps[idx]
        start = starts[idx]
        expected.append((float(val), 1, idx, start, step, intra))
        if val > 0:
            expected.append((-float(val), 0, idx, start, step, intra))
    items = d.get("items") or []
    if len(items) != len(expected):
        return False, "items=%d ≠ expected=%d" % (len(items), len(expected))
    for item, (mag, pol, idx, start, step, intra) in zip(items, expected):
        code = "%d%s%s" % (pol, format(idx, "03b"), format(intra, "04b"))
        if item.get("code") != code or item.get("polarity_code") != pol:
            return False, "code=%s 应为 %s（x_delta=%.6g）" % (item.get("code"), code, mag)
        if item.get("segment_number") != idx + 1:
            return False, "segment_number=%s 应为 %d（x_delta=%.6g）" % (
                item.get("segment_number"), idx + 1, mag)
        if abs(item.get("x_delta", 0) - mag) > 1e-8:
            return False, "x_delta=%.9g 应为 %.9g" % (item.get("x_delta", 0), mag)
        if abs(item.get("quantization_error_abs_delta", 0)) > step / 2.0 + 1e-6:
            return False, "量化误差 %.6gΔ 超过 Δ_i/2=%.3g" % (
                item.get("quantization_error_abs_delta", 0), step / 2.0)
        enc = item.get("encoding_level_delta", 0)
        dec = item.get("decoding_level_delta", 0)
        if pol == 1 and (enc < 0 or dec < 0):
            return False, "正极性样值出现负电平"
        if pol == 0 and (enc > 0 or dec > 0):
            return False, "负极性样值出现正电平"
    return True, "正负各 128 个区间中点 + 正负段边界共 %d 点全部码组/误差正确" % len(items)


exhaust_mags = []
starts0 = (0.0, 16.0, 32.0, 64.0, 128.0, 256.0, 512.0, 1024.0)
steps0 = (1.0, 1.0, 2.0, 4.0, 8.0, 16.0, 32.0, 64.0)
for s0, st0 in zip(starts0, steps0):
    for k0 in range(16):
        v0 = s0 + (k0 + 0.5) * st0
        exhaust_mags.extend([v0, -v0])
for b0 in (0, 16, 32, 64, 128, 256, 512, 1024, 2048):
    exhaust_mags.append(float(b0))
    if b0 > 0:
        exhaust_mags.append(-float(b0))
run_ok("A律13折线·穷举 8 段边界/128 区间中点（正负共 273 点）全部与段表一致",
       {"op": "pcm", "kind": "alaw13", "vp": 1, "x_delta": exhaust_mags},
       verify_exhaustive)


def verify_zero_and_neg_full(d, value):
    items = d.get("items") or []
    ok = (
        len(items) == 2
        and items[0]["code"] == "10000000" and items[0]["polarity_code"] == 1
        and near(items[0]["encoding_level_delta"], 0.0)
        and near(items[0]["decoding_level_delta"], 0.5)
        and near(items[0]["quantization_error_abs_delta"], 0.5)
        and items[1]["code"] == "01111111" and items[1]["polarity_code"] == 0
        and near(items[1]["encoding_level_delta"], -1984.0)
        and near(items[1]["decoding_level_delta"], -2016.0)
        and near(items[1]["quantization_error_abs_delta"], 32.0)
        and any("满量程" in w for w in (value.get("warnings") or []))
    )
    return ok, "0→10000000（ID=0.5Δ）；-2048Δ→01111111（ID=-2016Δ）并告警满量程"


run_ok("A律13折线·零值与负满量程边界：10000000 / 01111111 + 满量程告警",
       {"op": "pcm", "kind": "alaw13", "vp": 1, "x_delta": [0, -2048]},
       verify_zero_and_neg_full)


def verify_uniform_legacy(d, _value):
    ok = (
        "kind" not in d and "items" not in d
        and d.get("n_bits") == 8 and d.get("levels") == 256
        and near(d.get("delta_v", 0), 2.0 / 256.0)
        and near(d.get("bitrate_bit_s", 0), 64000.0)
        and near(d.get("sqnr_db", 0), 10.0 * math.log10(1.5 * (2 ** 16)), 1e-12)
    )
    return ok, "均匀量化旧字段/数值完全保留"


run_ok("pcm 旧路径回归：kind 缺省仍为均匀量化（Δ=1/128、64kbit/s、SQNR≈49.9258dB）",
       {"op": "pcm", "vp": 1, "n_bits": 8, "fs": 8000}, verify_uniform_legacy)

run_err("pcm alaw13 拒收超满量程 x", {"op": "pcm", "kind": "alaw13", "vp": 1, "x": 1.01},
        "超出满量程")
run_err("pcm alaw13 拒收非 8 位 n_bits",
        {"op": "pcm", "kind": "alaw13", "vp": 1, "n_bits": 4, "x": 0.1}, "固定 8 位")
run_err("pcm alaw13 拒收 x 与 x_delta 同时给",
        {"op": "pcm", "kind": "alaw13", "vp": 1, "x": 0.1, "x_delta": 100}, "二选一")
run_err("pcm 拒收未知 kind", {"op": "pcm", "kind": "bad", "vp": 1, "n_bits": 8},
        "只支持 uniform")
run_err("pcm alaw13 数组超过 4096 上限",
        {"op": "pcm", "kind": "alaw13", "vp": 1, "x_delta": [0] * 4097}, "超过 4096 上限")


# ---------------------------------------------------------------------------
# 2) digital_mod：2DPSK 差分编码/相位序列/带宽
# ---------------------------------------------------------------------------
print("=" * 78)
print("2) digital_mod：2DPSK 差分编码、相位序列与带宽")
print("=" * 78)


def verify_dpsk_exam(d, _value):
    eb = 10.0
    q = 0.5 * math.erfc(math.sqrt(eb))
    pe_cd = 2.0 * q * (1.0 - q)
    pe_dc = 0.5 * math.exp(-eb)
    ok = (
        d.get("scheme") == "2DPSK" and d.get("bits_per_symbol") == 1
        and d.get("encoded_bits") == [1, 1, 0, 1, 1, 1, 0]
        and d.get("phase_changes_deg") == [180.0, 0.0, 180.0, 180.0, 0.0, 0.0, 180.0]
        and d.get("phases_deg") == [180.0, 180.0, 0.0, 180.0, 180.0, 180.0, 0.0]
        and near(d.get("pe_bpsk_coherent", 0), q)
        and near(d.get("pe_coherent_diff_decode", 0), pe_cd)
        and near(d.get("pe_bit", 0), pe_cd)
        and near(d.get("pe_differential_coherent", 0), pe_dc)
        and near(d.get("baseband_bw_hz", 0), 38400.0)
        and near(d.get("passband_bw_hz", 0), 76800.0)
        and near(d.get("first_null_bw_hz", 0), 76800.0)
        and near(d.get("spectral_eff_bps_hz", 0), 64000.0 / 76800.0)
        and near(d.get("rs_baud", 0), 64000.0)
        and d.get("differential_rule") == "mark"
        and d.get("initial_ref_bit") == 0 and near(d.get("initial_phase_deg", 1), 0.0)
    )
    return ok, "encoded=%s phases=%s Bbase=38.4k B=76.8k Pe=%.4g" % (
        d.get("encoded_bits"), d.get("phases_deg"), d.get("pe_bit", 0))


run_ok("2DPSK·试卷序列 [1,0,1,1,0,0,1]：传号差分码/相移/相位与 76.8kHz 带宽",
       {"op": "digital_mod", "scheme": "2dpsk", "eb_n0_db": 10,
        "bits": [1, 0, 1, 1, 0, 0, 1], "differential_rule": "mark",
        "initial_ref_bit": 0, "initial_phase_deg": 0, "rs": 64000, "alpha": 0.2},
       verify_dpsk_exam)


def verify_dpsk_space(d, _value):
    ok = (
        d.get("encoded_bits") == [1, 1, 0]
        and d.get("phase_changes_deg") == [180.0, 0.0, 180.0]
        and d.get("phases_deg") == [270.0, 270.0, 90.0]
        and near(d.get("baseband_bw_hz", 0), 750.0)
        and near(d.get("passband_bw_hz", 0), 1500.0)
        and near(d.get("first_null_bw_hz", 0), 1500.0)
        and d.get("differential_rule") == "space"
    )
    return ok, "space 规则：[0,1,0]→encoded [1,1,0]、初相90°→[270,270,90]"


run_ok("2DPSK·空号差分(0翻转)+初相90°：编码/相位/带宽公式一致",
       {"op": "digital_mod", "scheme": "dpsk", "eb_n0_db": 20,
        "bits": [0, 1, 0], "differential_rule": "space",
        "initial_ref_bit": 0, "initial_phase_deg": 90, "rs": 1000, "alpha": 0.5},
       verify_dpsk_space)


def verify_dpsk_alias_ref1(d, value):
    ok = (
        d.get("scheme") == "2DPSK" and d.get("encoded_bits") == [0]
        and d.get("phase_changes_deg") == [180.0]
        and d.get("phases_deg") == [30.0]
        and d.get("initial_ref_bit") == 1
        and not value.get("warnings")
    )
    return ok, "dbpsk 别名可用；ref=1 初相30° 经1位翻转→状态0/相位30°"


run_ok("2DPSK·别名 dbpsk + 参考位1 + 初相30°：无未知键告警",
       {"op": "digital_mod", "scheme": "dbpsk", "eb_n0_db": 20, "bits": [1],
        "initial_ref_bit": 1, "initial_phase_deg": 30}, verify_dpsk_alias_ref1)


def verify_qpsk_rb_bw(d, _value):
    ok = (
        d.get("scheme") == "QPSK" and near(d.get("rs_baud", 0), 32000.0)
        and near(d.get("rb_bps", 0), 64000.0)
        and near(d.get("baseband_bw_hz", 0), 19200.0)
        and near(d.get("passband_bw_hz", 0), 38400.0)
        and near(d.get("first_null_bw_hz", 0), 38400.0)
        and near(d.get("spectral_eff_bps_hz", 0), 64000.0 / 38400.0)
        and near(d.get("pe_bit", 0), 3.872108215522038e-06)
    )
    return ok, "旧方案 qpsk：rb=64k→rs=32k，Bbase=19.2k，B=38.4k"


run_ok("digital_mod 旧方案扩展带宽：QPSK rb=64k/rolloff=0.2 → 基带19.2k、双边38.4k",
       {"op": "digital_mod", "scheme": "qpsk", "eb_n0_db": 10, "rb": 64000,
        "rolloff": 0.2}, verify_qpsk_rb_bw)


def verify_bfsk_bw(d, value):
    ok = (
        d.get("scheme") == "BFSK"
        and near(d.get("baseband_bw_hz", 0), 750.0)
        and near(d.get("passband_bw_hz", 0), 2500.0)
        and near(d.get("first_null_bw_hz", 0), 2500.0)
        and near(d.get("freq_sep_hz", 0), 1000.0)
        and not value.get("warnings")
    )
    return ok, "BFSK B=|f1-f2|+(1+α)Rs=1000+1.5×1000=2500Hz"


run_ok("BFSK 已调带宽：rs=1000/α=0.5/freq_sep=1000 → B=2.5kHz（正交不告警）",
       {"op": "digital_mod", "scheme": "bfsk", "eb_n0_db": 10, "rs": 1000,
        "alpha": 0.5, "freq_sep_hz": 1000}, verify_bfsk_bw)

run_err("2DPSK 拒收未知 differential_rule",
        {"op": "digital_mod", "scheme": "dpsk", "bits": [1], "differential_rule": "x"},
        "只支持 mark")
run_err("digital_mod 拒收 rs/rb 不一致",
        {"op": "digital_mod", "scheme": "dpsk", "bits": [1, 0], "rs": 1000, "rb": 2000},
        "rs 与 rb 不一致")
run_err("digital_mod 拒收超 4096 位 bits",
        {"op": "digital_mod", "scheme": "dpsk", "bits": [1] * 4097}, "超过 4096 上限")
run_err("digital_mod 拒收 alpha 无 rs/rb",
        {"op": "digital_mod", "scheme": "dpsk", "alpha": 0.2}, "需要同时给 rs")


# ---------------------------------------------------------------------------
# 3) matched_filter(kind=cosine_pulse)：解析余弦脉冲
# ---------------------------------------------------------------------------
print("=" * 78)
print("3) matched_filter(kind=cosine_pulse)：解析余弦脉冲能量与峰值 SNR")
print("=" * 78)


def verify_mf_no_fc(d, value):
    ok = (
        d.get("kind") == "cosine_pulse"
        and near(d.get("amplitude_v", 0), 0.01)
        and near(d.get("tb_s", 0), 1e-6)
        and d.get("fc_hz") is None
        and near(d.get("energy_j", 0), 5e-11)
        and near(d.get("energy_approx_j", 0), 5e-11)
        and near(d.get("peak_output", 0), 5e-11)
        and near(d.get("snr_peak_linear", 0), 1.0)
        and near(d.get("snr_peak_db", 1), 0.0)
        and near(d.get("t_peak_s", 0), 1e-6)
        and any("未给 fc_hz" in w for w in (value.get("warnings") or []))
        and all(c.get("pass") for c in value.get("checks", []))
    )
    return ok, "Q6：E=5e-11J、2E/N0=1=0dB、t_peak=1μs（无fc有显式近似告警）"


run_ok("matched_filter·Q6 解析入口（A=10mV,Tb=1μs,N0=1e-10）→ E=5e-11J、0dB",
       {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
        "tb": 1e-6, "n0": 1e-10}, verify_mf_no_fc)


def verify_mf_integer_fc(d, value):
    ok = (
        near(d.get("energy_j", 0), 5e-11)
        and near(d.get("energy_approx_j", 0), 5e-11)
        and near(d.get("snr_peak_db", 1), 0.0)
        and near(d.get("fc_tb_cycles", 0), 1.0)
        and d.get("fc_tb_integer") is True
        and not value.get("warnings")
        and all(c.get("pass") for c in value.get("checks", []))
    )
    return ok, "fc=1MHz·Tb=1μs→整 1 周期，E=A²Tb/2=5e-11J，无告警"


run_ok("matched_filter·fc=1MHz 整 1 周期：精确积分与数值积分复核全绿",
       {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
        "tb": 1e-6, "fc_hz": 1e6, "n0": 1e-10}, verify_mf_integer_fc)


def verify_mf_fractional_fc(d, value):
    amp, tb, fc, n0 = 0.01, 1e-6, 0.625e6, 1e-10
    e = amp * amp * (tb / 2.0 + math.sin(4.0 * math.pi * fc * tb) / (8.0 * math.pi * fc))
    snr = 2.0 * e / n0
    ok = (
        near(d.get("energy_j", 0), e, 1e-10)
        and near(d.get("energy_approx_j", 0), amp * amp * tb / 2.0)
        and near(d.get("snr_peak_linear", 0), snr, 1e-10)
        and near(d.get("snr_peak_db", 1), 10.0 * math.log10(snr), 1e-10)
        and near(d.get("fc_tb_cycles", 0), 0.625)
        and d.get("fc_tb_integer") is False
        and any("非整数周期" in w for w in (value.get("warnings") or []))
        and all(c.get("pass") for c in value.get("checks", []))
    )
    return ok, "fc·Tb=0.625：E=%.9gJ（比 A²Tb/2 高 11.29%%），SNR=%.6g" % (
        d.get("energy_j", 0), d.get("snr_peak_linear", 0))


run_ok("matched_filter·fc=0.625MHz 非整周期：精确积分 + 偏差告警（+11.29%）",
       {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
        "tb": 1e-6, "fc_hz": 0.625e6, "n0": 1e-10}, verify_mf_fractional_fc)


def verify_mf_zero_fc(d, value):
    ok = (
        near(d.get("energy_j", 0), 1e-10)
        and near(d.get("energy_approx_j", 0), 5e-11)
        and near(d.get("snr_peak_linear", 0), 2.0)
        and near(d.get("snr_peak_db", 1), 10.0 * math.log10(2.0))
        and any("直流" in w for w in (value.get("warnings") or []))
        and all(c.get("pass") for c in value.get("checks", []))
    )
    return ok, "fc=0→E=A²Tb=1e-10J（≠A²Tb/2）、SNR=2=3.0103dB，显式告警"


run_ok("matched_filter·fc=0 直流脉冲边界：E=A²Tb、SNR=2（3.0103dB）",
       {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
        "tb": 1e-6, "fc_hz": 0, "n0": 1e-10}, verify_mf_zero_fc)


def verify_mf_legacy(d, _value):
    ok = (
        "kind" not in d and "fc_hz" not in d
        and near(d.get("energy_j", 0), 14.0)
        and near(d.get("peak_output", 0), 14.0)
        and near(d.get("snr_peak_linear", 0), 280.0)
        and near(d.get("t_peak_s", 0), 3.0)
        and len(d.get("s", [])) == 3 and len(d.get("h", [])) == 3
    )
    return ok, "旧 s 数组路径输出字段/数值不变（E=14, SNR=280）"


run_ok("matched_filter 旧 s 数组路径回归：输出字段/数值完全保留",
       {"op": "matched_filter", "s": [1, 2, 3], "dt": 1, "n0": 0.1},
       verify_mf_legacy)

run_err("matched_filter 解析入口拒收未知 kind",
        {"op": "matched_filter", "kind": "sinc", "amplitude": 0.01, "tb": 1e-6, "n0": 1e-10},
        "只支持 cosine_pulse")
run_err("matched_filter 拒收 s 与 kind 同时给",
        {"op": "matched_filter", "kind": "cosine_pulse", "s": [1, 2],
         "amplitude": 0.01, "tb": 1e-6, "n0": 1e-10}, "二选一")
run_err("matched_filter 拒收负 fc_hz",
        {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
         "tb": 1e-6, "n0": 1e-10, "fc_hz": -1}, "必须 ≥ 0")
run_err("matched_filter 拒收 amplitude=0",
        {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0,
         "tb": 1e-6, "n0": 1e-10}, "必须 > 0")


def verify_mf_ultralow_fc(d, value):
    ok = (
        near(d.get("energy_j", 0), 1e-10)
        and near(d.get("energy_approx_j", 0), 5e-11)
        and d.get("fc_tb_integer") is False
        and any("非整数周期" in w for w in (value.get("warnings") or []))
        and all(c.get("pass") for c in value.get("checks", []))
    )
    return ok, "fc·Tb=1e-18→E≈A²Tb=1e-10J，不误判整数周期，显式告警"


run_ok("matched_filter·超低频 fc=1e-12 边界：不误判为 0 周期整数",
       {"op": "matched_filter", "kind": "cosine_pulse", "amplitude": 0.01,
        "tb": 1e-6, "fc_hz": 1e-12, "n0": 1e-10}, verify_mf_ultralow_fc)

run_err("pcm alaw13 拒收非整数 n_bits",
        {"op": "pcm", "kind": "alaw13", "vp": 1, "x": 0.38, "n_bits": 8.5},
        "n_bits 必须为整数 8")


def verify_nyquist_m2(d, _value):
    ok = (
        near(d.get("min_bw_hz", 0), 32000.0)
        and near(d.get("rb", 0), 64000.0)
        and near(d.get("spectral_eff", 0), 2.0)
    )
    return ok, "Rs=64kBaud,M=2,α=0→B=32kHz,Rb=64kbps,η=2bit/s/Hz"


run_ok("nyquist_rolloff·二进制 α=0：Rb=Rs（不是 2Rs）",
       {"op": "nyquist_rolloff", "rs": 64000, "alpha": 0, "m": 2},
       verify_nyquist_m2)


def verify_nyquist_m4(d, _value):
    ok = (
        near(d.get("min_bw_hz", 0), 38400.0)
        and near(d.get("rb", 0), 128000.0)
        and near(d.get("spectral_eff", 0), 128000.0 / 38400.0)
    )
    return ok, "M=4→Rb=2Rs=128kbps，B=38.4kHz，η=3.3333bit/s/Hz"


run_ok("nyquist_rolloff·M=4 α=0.2：Rb=Rs·log2(M)",
       {"op": "nyquist_rolloff", "rs": 64000, "alpha": 0.2, "m": 4},
       verify_nyquist_m4)


print("=" * 78)
print("通信内核扩展回归：共 %d 项断言，失败 %d 项" % (CHECKS, len(FAILURES)))
for name in FAILURES:
    print("  失败：%s" % name)
sys.exit(1 if FAILURES else 0)