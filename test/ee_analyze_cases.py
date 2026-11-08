# -*- coding: utf-8 -*-
"""ee.py 冒烟测试：mna / bjt / filter / rectifier / buck / osc555。"""
import json
import math
import os
import subprocess
import sys

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(HERE, "scripts", "ee.py")
PY = os.environ.get("MECH_EE_PYTHON") or sys.executable

RESULTS = []


def run(spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run([PY, SCRIPT, "--spec-json", payload],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [line for line in (proc.stdout or "").strip().splitlines() if line.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单个 JSON：%r" % (proc.stdout or "")[:200]}
    return json.loads(lines[0])


def record(name, passed, detail=""):
    RESULTS.append((name, bool(passed), detail))
    print("%-4s %-58s %s" % ("PASS" if passed else "FAIL", name, detail))


def checks_ok(v):
    return all(c.get("pass") for c in v.get("checks", []))


def data_of(v, key, default=None):
    return (v.get("data") or {}).get(key, default)


# ---- mna：分压电路（教科书答案：V1=3.33,V2=6.67? 不——V 5V 串 R1=1k R2=2k：V(R2)=3.33）----
v = run({"op": "mna", "ground": "0",
         "elements": [{"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 5.0},
                      {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": 1000.0},
                      {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": 2000.0}]})
volts = data_of(v, "voltages", {})
record("mna：分压电路节点电压", v.get("ok") and checks_ok(v)
       and abs(volts.get("1", 0) - 5.0) < 1e-9 and abs(volts.get("2", 0) - 5.0 * 2000 / 3000) < 1e-9,
       str(volts))
record("mna：KCL 与功率平衡复核全过", v.get("ok") and checks_ok(v))

# ---- mna：惠斯通电桥（不平衡）+ 0V 导线 ----
v = run({"op": "mna", "ground": "0",
         "elements": [{"type": "V", "name": "V1", "nodes": ["1", "0"], "value": 10.0},
                      {"type": "R", "name": "R1", "nodes": ["1", "2"], "value": 1000.0},
                      {"type": "R", "name": "R2", "nodes": ["2", "0"], "value": 1000.0},
                      {"type": "R", "name": "R3", "nodes": ["1", "3"], "value": 1100.0},
                      {"type": "R", "name": "R4", "nodes": ["3", "0"], "value": 900.0},
                      {"type": "R", "name": "R5", "nodes": ["2", "3"], "value": 5000.0}]})
volts = data_of(v, "voltages", {})
v23 = volts.get("2", 0) - volts.get("3", 0)
# V2 = 10×1000/2000 = 5.0；V3 = 10×900/2000 = 4.5（R5 上电流 0.1mA 会轻微拉偏，但 R5=5k 远大于
# 桥臂，偏移 < 0.5%）——精确值由解算给出，断言用宽窗
# 精确解：两侧戴维南（V2oc=5, Rth2=500；V3oc=4.5, Rth3=495）经 R5=5k 构成回路：
# V23 = 0.5 × 5000/(500+5000+495) ≈ 0.417V（空载 0.5V 被流经 R5 的电流拉偏——这正是 MNA 的价值）
expected_v23 = 0.5 * 5000.0 / (500.0 + 5000.0 + 495.0)
record("mna：惠斯通电桥（V2−V3 ≈ 0.417V，含 R5 负载效应）",
       v.get("ok") and checks_ok(v) and abs(v23 - expected_v23) < 0.01,
       "V2=%.4f V3=%.4f V23=%.4f（期望 %.4f）" % (volts.get("2", 0), volts.get("3", 0), v23, expected_v23))

# ---- mna：电流源 + 并联电阻 ----
v = run({"op": "mna", "ground": "0",
         "elements": [{"type": "I", "name": "I1", "nodes": ["0", "1"], "value": 0.001},
                      {"type": "R", "name": "R1", "nodes": ["1", "0"], "value": 4700.0}]})
volts = data_of(v, "voltages", {})
record("mna：1mA×4.7k → 节点电压 4.7V", v.get("ok") and checks_ok(v) and abs(volts.get("1", 0) - 4.7) < 1e-9,
       str(volts))

# ---- bjt：分压偏置（精确解：IB=2.0116e-5, IC=3.0174mA, IE=3.0375mA, VCE=7.555V，放大区）----
v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 10000, "r2": 2200,
         "rc": 1000, "re": 470, "beta": 150})
region = data_of(v, "region")
vce = data_of(v, "vce_v")
ic = data_of(v, "ic_a")
record("bjt：分压偏置工作点（IC≈3.017mA，VCE≈7.555V，放大区）",
       v.get("ok") and checks_ok(v) and region == "active"
       and abs(ic - 3.0174e-3) < 1e-5 and abs(vce - 7.555) < 0.05,
       "region=%s IC=%.4g mA VCE=%.3g V" % (region, ic * 1000, vce))

# ---- bjt：深度饱和（RC 只流 IC：IC=(VCC−VCE,sat−IB·RE)/(RC+RE)=118mA；βIB=1.06A >> IC）----
v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 1000, "r2": 1000,
         "rc": 100, "re": 0, "beta": 100})
ic_expect = (12.0 - 0.2) / 100.0
record("bjt：饱和区（IC=(VCC−VCE,sat−IB·RE)/(RC+RE)=118mA < β·IB=1.06A）",
       v.get("ok") and checks_ok(v) and data_of(v, "region") == "saturation"
       and abs(data_of(v, "ic_a") - ic_expect) < 1e-6,
       "region=%s IC=%.4g mA（期望 %.4g mA）" % (data_of(v, "region"), data_of(v, "ic_a", 0) * 1000, ic_expect * 1000))

# ---- bjt：截止（VTH < 0.7）----
v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 100000, "r2": 2200,
         "rc": 1000, "re": 0, "beta": 100})
record("bjt：VTH 不足 → 截止", v.get("ok") and data_of(v, "region") == "cutoff"
       and data_of(v, "ic_a") == 0.0, str(data_of(v, "region")))

# ---- filter：SK 低通 Butterworth（fc=1kHz, Q=0.707）----
v = run({"op": "filter", "topology": "sk_lp", "fc": 1000.0, "q": 0.7071, "c2": 1e-7})
parts = data_of(v, "parts", {})
ver = data_of(v, "verification", {})
c1 = parts.get("C1", 0)
c2 = parts.get("C2", 0)
r1 = parts.get("R1", 0)
record("filter：SK 低通 C1/C2 = 4Q²", v.get("ok") and checks_ok(v)
       and abs(c1 / c2 - 4 * 0.7071 ** 2) < 1e-9, "C1=%.4g C2=%.4g" % (c1, c2))
record("filter：重算 fc/Q 与要求一致", v.get("ok") and checks_ok(v)
       and abs(ver.get("fc_recomputed", 0) - 1000.0) / 1000.0 < 1e-3
       and abs(ver.get("q_recomputed", 0) - 0.7071) / 0.7071 < 1e-3,
       str(ver))
# num/den 与 bode 对接：den = [a,b,1]，fc 从 den 重算
den = data_of(v, "den_desc", [1.0, 2.0, 1.0])
fc_from_den = 1.0 / (2 * math.pi * math.sqrt(den[0])) if len(den) == 3 else 0
record("filter：den 可直接喂 preset=bode（fc 回算一致）",
       abs(fc_from_den - 1000.0) / 1000.0 < 1e-3, "den=%s" % den)

# ---- rectifier：全波 12V/50Hz/2200μF/0.5A ----
v = run({"op": "rectifier", "type": "full", "v_rms": 12.0, "f_mains": 50.0, "c": 2200e-6, "i_load": 0.5})
vpk = data_of(v, "v_pk_out")
rip_lin = data_of(v, "ripple_linear")
rip_exp = data_of(v, "ripple_exp")
record("rectifier：Vpk = 12√2 − 1.4 ≈ 15.57", v.get("ok") and checks_ok(v) and abs(vpk - 15.5698) < 0.01,
       "Vpk=%.3f" % vpk)
record("rectifier：纹波线性式 ≈ 0.5/(100·2200μ) ≈ 2.27V", abs(rip_lin - 0.5 / (100 * 2200e-6)) < 0.01,
       "%.3f V" % rip_lin)
record("rectifier：指数式 ≤ 线性式（恒流近似偏保守）且同量级",
       0 < rip_exp <= rip_lin < rip_exp * 1.15,
       "%.3f vs %.3f" % (rip_lin, rip_exp))

# ---- buck：12V→5V, 100kHz, 47μH, 100μF, 5Ω ----
v = run({"op": "buck", "vin": 12.0, "vout": 5.0, "fs": 100000.0, "l": 47e-6, "c": 100e-6, "r_load": 5.0})
record("buck：D = 5/12（伏秒平衡+功率平衡复核）",
       v.get("ok") and checks_ok(v) and abs(data_of(v, "duty") - 5.0 / 12.0) < 1e-12,
       "D=%.4f" % data_of(v, "duty", 0))
d_il = data_of(v, "delta_i_l", 0)
record("buck：ΔI_L = Vin·D(1−D)/(L·fs) ≈ 0.6206A",
       abs(d_il - 12.0 * (5.0 / 12.0) * (7.0 / 12.0) / (47e-6 * 1e5)) < 1e-6, "%.4f A" % d_il)
record("buck：CCM 判定（I_out=1A > ΔI_L/2）", data_of(v, "mode") == "CCM")

# ---- osc555：RA=1k RB=4.7k C=10μ ----
v = run({"op": "osc555", "ra": 1000.0, "rb": 4700.0, "c": 10e-6})
freq = data_of(v, "freq_hz", 0)
duty = data_of(v, "duty", 0)
f_expect = 1.0 / (math.log(2) * 10e-6 * (1000 + 9400))
# 真实频率含 v_sat=0.1 的放电修正，与教材 ln2 式相差 ≤3%（v_sat 项已生效）
record("osc555：真实频率与教材 ln2 式相差 ≤3%（v_sat=0.1）",
       v.get("ok") and checks_ok(v) and abs(freq - f_expect) / f_expect <= 0.03,
       "f=%.3f Hz（理想 %.3f Hz，%.2f%%）"
       % (freq, f_expect, (freq - f_expect) / f_expect * 100))
duty_expect = (1000 + 4700) / (1000 + 2 * 4700)
record("osc555：v_sat 拉长放电 → 占空比低于理想值且仍 >50%",
       0.5 < duty < duty_expect,
       "duty=%.4f（理想 %.4f）" % (duty, duty_expect))

# ---- 错误路径：MNA 悬空节点（只有电流源的浮地）----
v = run({"op": "mna", "ground": "0",
         "elements": [{"type": "I", "name": "I1", "nodes": ["0", "1"], "value": 0.001}]})
record("mna：奇异电路给出可读错误（不假装成功）",
       v.get("ok") is False and ("奇异" in str(v.get("error")) or "悬空" in str(v.get("error"))),
       str(v.get("error"))[:80])

# ---- M2-12：bjt Early 电压扩展（可选字段；既有输出不变）----
vt_expected = 1.380649e-23 / 1.602176634e-19 * 300.15  # CODATA kT/q @ 300.15 K
v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 10000,
         "r2": 2200, "rc": 1000, "re": 470, "beta": 150, "va": 100})
data_bjt = v.get("data") or {}
gm_expected = data_bjt.get("ic_a", 0) / vt_expected
ok = (v.get("ok") and data_bjt.get("va_v") == 100.0
      and data_bjt.get("vt_v") is not None
      and abs(data_bjt.get("vt_v") - vt_expected) <= 1e-9 * vt_expected
      and data_bjt.get("gm_s") is not None
      and abs(data_bjt.get("gm_s") - gm_expected) <= 1e-9 * gm_expected
      and data_bjt.get("ro_ohm") is not None
      and abs(data_bjt.get("ro_ohm") - 100.0 / data_bjt.get("ic_a", 1))
      <= 1e-9 * (100.0 / data_bjt.get("ic_a", 1))
      and data_bjt.get("intrinsic_gain") is not None
      and abs(data_bjt.get("intrinsic_gain") - 100.0 / vt_expected)
      <= 1e-6 * (100.0 / vt_expected)
      and data_bjt.get("r_pi_ohm") is not None
      and abs(data_bjt.get("r_pi_ohm") - 150.0 / gm_expected)
      <= 1e-9 * (150.0 / gm_expected))
record("bjt Early（divider 有源点）：ro=VA/IC、gm=IC/VT、rπ=β/gm、增益=VA/VT≈3868", ok,
       "ro=%r gain=%r" % (data_bjt.get("ro_ohm"), data_bjt.get("intrinsic_gain")))

v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 10000,
         "r2": 2200, "rc": 1000, "re": 470, "beta": 150})
ok = (v.get("ok") and (v.get("data") or {}).get("va_v") is None
      and (v.get("data") or {}).get("ro_ohm") is None)
record("bjt 不给 va：既有行为不变（Early 字段如实为空）", ok,
       "ro=%r" % (v.get("data") or {}).get("ro_ohm"))

v = run({"op": "bjt", "kind": "npn", "config": "divider", "vcc": 12, "r1": 10000,
         "r2": 2200, "rc": 1000, "re": 470, "beta": 150, "va": 100, "t_c": 27})
ok = (v.get("ok") and (v.get("data") or {}).get("vt_v") is not None
      and abs((v.get("data") or {}).get("vt_v") - vt_expected) <= 1e-9 * vt_expected)
record("bjt t_c 默认 27°C：VT=kT/q 与 CODATA 同源", ok, str((v.get("data") or {}).get("vt_v")))

# ---- filter 追加 1：E24 两元件联合遍历（必须报出实际 fc 与偏差）----
v = run({"op": "filter", "topology": "sk_lp", "fc": 1000.0, "q": 0.7071,
         "c2": 1e-7, "series": "E24"})
d = v.get("data") or {}
quant = d.get("quantization") or {}
ver_q = d.get("verified") or {}
dev_joint = quant.get("fc_dev_pct")
dev_near = quant.get("nearest_fc_dev_pct")
record("filter：E24 联合遍历 |Δfc| ≤ 各自就近取整（且报出实际 fc）",
       v.get("ok") and checks_ok(v) and dev_joint is not None and dev_near is not None
       and dev_joint <= dev_near + 1e-9
       and abs(ver_q.get("fc_hz", 0) - 1000.0) / 1000.0 <= 0.01,
       "联合 %.4f%% vs 就近 %.4f%%，实际 fc=%.6g Hz（%.4f%%）"
       % (dev_joint or 0, dev_near or 0, ver_q.get("fc_hz", 0), ver_q.get("fc_dev_pct", 0)))

# ---- filter 追加 2：运放 GBW=1MHz / A0=1e5 / G=10 → 闭环带宽 100kHz ±2% ----
v = run({"op": "filter", "topology": "sk_lp", "fc": 1000.0, "q": 0.7071, "c2": 1e-7,
         "series": "E24", "gbw": 1e6, "a0": 1e5, "gain": 10})
opamp = (v.get("data") or {}).get("opamp") or {}
actual_fc = opamp.get("actual_fc_hz")
record("filter：GBW=1MHz/G=10 → 闭环带宽 100kHz ±2%",
       v.get("ok") and checks_ok(v) and actual_fc is not None
       and abs(actual_fc - 100000.0) <= 0.02 * 100000.0,
       "actual_fc=%.6g Hz（偏差 %.3f%%）"
       % (actual_fc or 0, ((actual_fc or 0) - 100000.0) / 100000.0 * 100))

# ---- filter 追加 3：SR=0.5 V/µs, Vpk=1 V → f_max ≈ 79.6 kHz ±1% ----
v = run({"op": "filter", "topology": "sk_lp", "fc": 1000.0, "q": 0.7071, "c2": 1e-7,
         "series": "E24", "sr": 0.5, "vpk": 1.0})
f_max = ((v.get("data") or {}).get("opamp") or {}).get("f_max_hz")
f_max_expect = 0.5e6 / (2.0 * math.pi)
record("filter：SR=0.5V/µs, Vpk=1V → f_max ≈ 79.6kHz ±1%",
       v.get("ok") and checks_ok(v) and f_max is not None
       and abs(f_max - f_max_expect) <= 0.01 * f_max_expect,
       "f_max=%.7g Hz（解析 %.7g Hz）" % (f_max or 0, f_max_expect))

# ---- rectifier 追加：半波 tran 稳态（自洽 + 导通角 + 积分均值）----
v = run({"op": "rectifier", "type": "half", "v_rms": 12.0, "f_mains": 50.0,
         "c": 2200e-6, "i_load": 0.5})
d = v.get("data") or {}
vmax, vmin, vavg = d.get("v_max"), d.get("v_min"), d.get("v_avg")
ss_err = d.get("steady_state_err")
record("rectifier：半波 tran 稳态（包络差 + 导通角 + 均值落在 [vmin,vmax]）",
       v.get("ok") and checks_ok(v) and ss_err is not None and vmax and vmin
       and ss_err <= 1e-4 * max(abs(vmax), abs(vmin))
       and 0.0 < d.get("conduction_angle_deg", 0) < 180.0
       and vmin < vavg < vmax,
       "Δ=%.3g V，导通角 %.1f°，Vavg=%.4g V"
       % (ss_err or 0, d.get("conduction_angle_deg", 0), vavg or 0))

# ---- osc555 追加：vcc=3V 供电时 v_sat=0.1 让 f 相对理想下降 ≥3% ----
v = run({"op": "osc555", "ra": 1000.0, "rb": 10000.0, "c": 10e-9, "vcc": 3.0,
         "v_sat": 0.1, "t_pd": 20e-6})
d = v.get("data") or {}
dev = d.get("deviation_pct")
f_max = d.get("f_max_hz")
record("osc555：v_sat=0.1 时 f 相对理想下降 ≥3%，f_max=1/(2·t_pd)",
       v.get("ok") and checks_ok(v) and dev is not None and dev <= -3.0
       and f_max is not None and abs(f_max - 1.0 / (2.0 * 20e-6)) <= 1e-6,
       "deviation=%.3f%%，f_max=%.6g Hz" % (dev or 0, f_max or 0))

# ---- 汇总 ----
passed = sum(1 for _, ok, _ in RESULTS if ok)
print("")
print("%d/%d passed" % (passed, len(RESULTS)))
sys.exit(0 if passed == len(RESULTS) else 1)
