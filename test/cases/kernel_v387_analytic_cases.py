#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.7 独立解析对账门：不依赖 golden/probe 自洽，直接用解析公式复核内核输出。

覆盖：
  P0 修复：rf:fresnel_multilayer TE/TM、em:maxwell_boundary TM、analog:schmitt、
           analog:bode_stability 展开相位、ic:single_stage CD 输出电阻、
           dsp:frequency_sampling 奇/偶 N、semi:hall 符号；
  新增算子：analog:bjt_amp、semi:band polynomial、semi:cmos_inverter、digital:msi_logic、mcu:asm_delay；
  契约修补：rf theta_i 别名冲突、semi:ald 半饱和剂量、digital:kmap/gate_cost、
           mcu:memory_map 十六进制、mcu:interrupt stc8h 固定向量优先级。

跑法：python test/cases/kernel_v387_analytic_cases.py   （退出码 0=全过）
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
sys.path.insert(0, SCRIPTS)

CHECKS = 0
FAILURES = []


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-62s %s" % ("PASS" if ok else "FAIL", name, str(note)[:100]))


def close(a, b, rel=1e-9, abs_=1e-12):
    try:
        return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))
    except (TypeError, ValueError):
        return False


def run(kernel, spec):
    payload = json.dumps(spec, ensure_ascii=False)
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json", payload],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "JSON 解析失败：%s" % exc}


def run_ok(name, kernel, spec):
    out = run(kernel, spec)
    if not out.get("ok"):
        check(name, False, "内核报错：%s" % str(out.get("error"))[:100])
        return None
    bad = [c for c in out.get("checks", []) if not c.get("pass")]
    if bad:
        check(name, False, "内核 checks 未过：%s" % json.dumps(bad, ensure_ascii=False)[:100])
        return None
    return out


def run_err(name, kernel, spec, expect):
    out = run(kernel, spec)
    ok = (not out.get("ok")) and expect.lower() in str(out.get("error", "")).lower()
    check(name, ok, out.get("error", "") if not ok else "按预期报错")
    return out


def finite_close(name, got, want, rel=1e-9, abs_=1e-12):
    ok = got is not None and close(got, want, rel=rel, abs_=abs_)
    check(name, ok, "got=%r want=%r" % (got, want))


# =====================================================================
# 1. rf:fresnel_multilayer TE/TM 波阻抗与 theta 别名
# =====================================================================
theta_i = 30.0
n1, n2 = 1.0, 2.0
ci = math.cos(math.radians(theta_i))
st = n1 / n2 * math.sin(math.radians(theta_i))
ct = math.sqrt(1.0 - st * st)
g_te = (n1 * ci - n2 * ct) / (n1 * ci + n2 * ct)
g_tm = (n1 * ct - n2 * ci) / (n1 * ct + n2 * ci)
for pol, g, label in (("te", g_te, "TE"), ("tm", g_tm, "TM")):
    o = run_ok("rf:fresnel_multilayer %s 零厚度解析对账" % label, "rf", {
        "op": "fresnel_multilayer", "n_in": n1, "n_out": n2,
        "theta_i_deg": theta_i, "layers": [{"n": n2, "d_m": 0.0}], "pol": pol})
    if o:
        finite_close("  └ R=%s² 独立闭式" % label, o["data"].get("r_power"), abs(g) ** 2)
# theta_i 别名（rf:fresnel 用 theta_i；fresnel_multilayer 用 theta_i_deg）
o = run_ok("rf:fresnel 同时接受 theta_i / theta_i_deg", "rf", {
    "op": "fresnel", "n1": 1.0, "n2": 1.5, "theta_i_deg": 30.0, "pol": "te"})
if o:
    finite_close("  └ fresnel(theta_i_deg=30) TE R", o["data"].get("te", {}).get("R"),
                 0.057796105403213074)
run_err("rf:fresnel theta_i 与 theta_i_deg 冲突应报错", "rf", {
    "op": "fresnel", "n1": 1.0, "n2": 1.5, "theta_i": 10.0, "theta_i_deg": 30.0, "pol": "te"},
    "同时给出")
th_b = math.degrees(math.atan(n2 / n1))
o = run_ok("rf:fresnel_multilayer TM Brewster 角 R≈0", "rf", {
    "op": "fresnel_multilayer", "n_in": 1.0, "n_out": 2.0,
    "theta_i_deg": th_b, "layers": [{"n": 2.0, "d_m": 0.0}], "pol": "tm"})
if o:
    finite_close("  └ TM R(θB)=0", o["data"].get("r_power"), 0.0, abs_=1e-12)
    finite_close("  └ brewster_angle_deg=atan(n2/n1)", o["data"].get("brewster_angle_deg"), th_b)

# =====================================================================
# 2. em:maxwell_boundary TM 符号与 Brewster
# =====================================================================
n1, n2 = 1.0, 2.0
ci = math.cos(math.radians(30.0))
st = n1 / n2 * math.sin(math.radians(30.0))
ct = math.sqrt(1.0 - st * st)
e_te = (n1 * ci - n2 * ct) / (n1 * ci + n2 * ct)
e_tm = (n1 * ct - n2 * ci) / (n1 * ct + n2 * ci)
o = run_ok("em:maxwell_boundary er1=1/er2=4,30° 双极化解析", "em", {
    "op": "maxwell_boundary", "er1": 1.0, "er2": 4.0, "theta_i": 30.0})
if o:
    d = o["data"]
    finite_close("  └ gamma_te", d.get("gamma_te"), e_te)
    finite_close("  └ gamma_tm（不再复用 TE）", d.get("gamma_tm"), e_tm)
    finite_close("  └ R_power_te", d.get("r_power_te"), e_te ** 2)
    finite_close("  └ R_power_tm", d.get("r_power_tm"), e_tm ** 2)
    finite_close("  └ brewster=atan(2)", d.get("brewster_angle_deg"), math.degrees(math.atan(2.0)))
    finite_close("  └ TE R+T=1", d.get("r_power_te", 0) + d.get("t_power_te", 0), 1.0)
    finite_close("  └ TM R+T=1", d.get("r_power_tm", 0) + d.get("t_power_tm", 0), 1.0)
o = run_ok("em:maxwell_boundary TM Brewster 角 Γ_tm≈0", "em", {
    "op": "maxwell_boundary", "er1": 1.0, "er2": 4.0,
    "theta_i": math.degrees(math.atan(2.0))})
if o:
    finite_close("  └ Γ_tm(θB)", o["data"].get("gamma_tm"), 0.0, abs_=1e-12)
    finite_close("  └ R_power_tm(θB)", o["data"].get("r_power_tm"), 0.0, abs_=1e-12)

# =====================================================================
# 3. analog:schmitt（R1 输出→V+；R2 V+→Vref）
# =====================================================================
o = run_ok("analog:schmitt R1=10k/R2=20k/Vom=12 解析", "analog", {
    "op": "schmitt", "r1": 10000.0, "r2": 20000.0, "vom": 12.0})
if o:
    finite_close("  └ VT+=(R2·Vom+R1·Vref)/(R1+R2)=8", o["data"].get("vt_plus_v"), 8.0)
    finite_close("  └ VT-=-8", o["data"].get("vt_minus_v"), -8.0)
    finite_close("  └ 回差=16", o["data"].get("hysteresis_v"), 16.0)
    finite_close("  └ 行为仿真 sim_up=8", o["data"].get("sim_up_v"), 8.0)
o = run_ok("analog:schmitt vref=2 解析", "analog", {
    "op": "schmitt", "r1": 10000.0, "r2": 20000.0, "vom": 12.0, "vref": 2.0})
if o:
    finite_close("  └ VT+=(240+20)/30=8.6666667", o["data"].get("vt_plus_v"), 260.0 / 30.0)
    finite_close("  └ VT-=(-240+20)/30=-7.3333333", o["data"].get("vt_minus_v"), -220.0 / 30.0)
    finite_close("  └ 回差仍为16", o["data"].get("hysteresis_v"), 16.0)

# =====================================================================
# 4. analog:bode_stability 展开相位 + GM（三极点）
# =====================================================================
poles = [1000.0, 1e6, 1e8]
dc = 10000.0


def mag(f):
    return dc / math.sqrt(math.prod(1.0 + (f / p) ** 2 for p in poles))


def phase_deg(f):
    return sum(-math.degrees(math.atan(f / p)) for p in poles) - 360.0 if False else sum(
        -math.degrees(math.atan(f / p)) for p in poles)


def bisect_inc(fn, lo, hi, target, n=200):
    """fn 单调递增；返回 fn(f)=target 的根。"""
    for _ in range(n):
        mid = 0.5 * (lo + hi)
        if fn(mid) < target:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


fc = bisect_inc(lambda f: 1.0 / mag(f), 1.0, 1e12, 1.0)
pm_ref = 180.0 + phase_deg(fc)
# 相位穿越：sum atan(f/p)=180°（单调递增）
f180 = bisect_inc(lambda f: -phase_deg(f), 1.0, 1e15, 180.0)
gm_ref = -20.0 * math.log10(mag(f180))
o = run_ok("analog:bode_stability 三极点展开相位解析", "analog", {
    "op": "bode_stability", "poles_hz": poles, "dc_gain": dc})
if o:
    d = o["data"]
    finite_close("  └ PM=180+Σ(-atan(fc/p))", d.get("pm_deg"), pm_ref, rel=1e-7)
    finite_close("  └ GM=-20log|A(f180)|", d.get("gm_db"), gm_ref, rel=1e-7)
    finite_close("  └ f180 相位穿越点", d.get("phase_crossover_hz"), f180, rel=1e-7)

# =====================================================================
# 5. ic:single_stage CD 输出电阻
# =====================================================================
kn, wl, vov, lam, vds, eta = 1e-4, 10.0, 0.2, 0.05, 0.5, 0.2
gm = kn * wl * vov * (1.0 + lam * vds)
id_op = 0.5 * kn * wl * vov * vov * (1.0 + lam * vds)
ro = 1.0 / (lam * id_op)
gm_eff = gm + eta * gm
rout_ref = 1.0 / (gm_eff + 1.0 / ro)
av_ref = gm_eff * ro / (1.0 + gm_eff * ro)
o = run_ok("ic:single_stage kind=cd 输出电阻解析", "ic", {
    "op": "single_stage", "kind": "cd", "kn": kn, "wl": wl,
    "vov": vov, "lambda": lam, "vds": vds, "eta": eta})
if o:
    finite_close("  └ rout=1/(gm_eff+1/ro)", o["data"].get("rout_ohm"), rout_ref)
    finite_close("  └ Av=gm_eff·ro/(1+gm_eff·ro)", o["data"].get("av_vv"), av_ref)

# =====================================================================
# 5b. analog:bjt_amp 分压偏置单管：节点法 Q 点与 CE/CC/CB 闭式
# =====================================================================
VCC, R1, R2, RC, RE, beta, RL, VBE, VT = 12.0, 10000.0, 2200.0, 1000.0, 470.0, 150.0, 2000.0, 0.7, 0.025852
VTH = VCC * R2 / (R1 + R2)
RTH = R1 * R2 / (R1 + R2)
IB = (VTH - VBE) / (RTH + (beta + 1.0) * RE)
IC = beta * IB
IE = (beta + 1.0) * IB
VE = IE * RE
VC = VCC - IC * RC
VCE = VC - VE
GM = IC / VT
RPI = beta / GM
base_spec = {"op": "bjt_amp", "vcc": VCC, "r1": R1, "r2": R2, "rc": RC, "re": RE,
             "beta": beta, "rl": RL, "vt_v": VT}
o = run_ok("analog:bjt_amp CE 整题节点法解析", "analog", dict(base_spec, config="ce"))
if o:
    d = o["data"]
    finite_close("  └ IC=β(VTH−VBE)/(RTH+(β+1)RE)", d.get("ic_a"), IC)
    finite_close("  └ VCE=VCC−IC·RC−IE·RE", d.get("vce_v"), VCE)
    finite_close("  └ gm=IC/VT", d.get("gm_s"), GM)
    finite_close("  └ rπ=β/gm", d.get("rpi_ohm"), RPI)
    finite_close("  └ CE Av=−gm(RC‖RL)", d.get("av_vv"), -GM * (RC * RL / (RC + RL)))
    finite_close("  └ CE Ri=RTH‖rπ", d.get("ri_ohm"), RTH * RPI / (RTH + RPI))
    finite_close("  └ CE Ro=RC（不含 RL）", d.get("ro_ohm_output"), RC)
o = run_ok("analog:bjt_amp CC 射随器闭式解析", "analog", dict(base_spec, config="cc"))
if o:
    reac = RE * RL / (RE + RL)
    av_cc = (beta + 1.0) * reac / (RPI + (beta + 1.0) * reac)
    finite_close("  └ CC Av=(β+1)Re′/(rπ+(β+1)Re′)", o["data"].get("av_vv"), av_cc)
    finite_close("  └ CC Ro=RE‖rπ/(β+1)", o["data"].get("ro_ohm_output"), RE * (RPI / (beta + 1.0)) / (RE + RPI / (beta + 1.0)))
o = run_ok("analog:bjt_amp CB 共基极闭式解析", "analog", dict(base_spec, config="cb"))
if o:
    finite_close("  └ CB Av=+gm(RC‖RL)", o["data"].get("av_vv"), GM * (RC * RL / (RC + RL)))
    finite_close("  └ CB Ri=RE‖rπ/(β+1)", o["data"].get("ri_ohm"), RE * (RPI / (beta + 1.0)) / (RE + RPI / (beta + 1.0)))

# =====================================================================
# 6. dsp:frequency_sampling 奇/偶 N
# =====================================================================
o = run_ok("dsp:frequency_sampling N=9 默认 passband_bins 不再越界", "dsp", {
    "op": "frequency_sampling",
    "h_mag": [1, 1, 1, 1, 0.5, 0, 0, 0, 0]})
if o:
    d = o["data"]
    check("  └ N=9 默认 bins=n//2-1=3", d.get("passband_bins") == 3, "bins=%r" % d.get("passband_bins"))
    check("  └ 奇 N 为 Type I", d.get("linear_phase_type") == "I", d.get("linear_phase_type"))
    h = d.get("h_taps", [])
    sym = len(h) == 9 and all(abs(h[i] - h[8 - i]) < 1e-9 for i in range(9))
    check("  └ N=9 h[n]=h[N-1-n] 线性相位对称", sym)
o = run_ok("dsp:frequency_sampling N=8 支持偶 N Type II", "dsp", {
    "op": "frequency_sampling", "h_mag": [1, 1, 1, 1, 0, 0, 0, 0]})
if o:
    d = o["data"]
    check("  └ N=8 返回 n=8 且偶 N 不报错", d.get("n") == 8, "n=%r" % d.get("n"))
    check("  └ 偶 N 为 Type II", d.get("linear_phase_type") == "II", d.get("linear_phase_type"))
    check("  └ 偶 N 默认 bins=2", d.get("passband_bins") == 2, "bins=%r" % d.get("passband_bins"))
    h = d.get("h_taps", [])
    check("  └ N=8 h[n]=h[N-1-n]", len(h) == 8 and all(abs(h[i] - h[7 - i]) < 1e-9 for i in range(8)))
run_err("dsp:frequency_sampling N=8 且 h_mag[N/2]≠0 明确报错", "dsp", {
    "op": "frequency_sampling", "h_mag": [1, 1, 1, 1, 1, 0, 0, 0]}, "N/2")

# =====================================================================
# 7. semi:hall 符号（电子 R_H<0、空穴 R_H>0）
# =====================================================================
I, B, d = 1e-3, 0.5, 1e-4
VH = 0.005
RH_mag = VH * d / (I * B)
for carrier, sign in (("electron", -1.0), ("hole", +1.0)):
    o = run_ok("semi:hall %s 符号解析" % carrier, "semi", {
        "op": "hall", "i_a": I, "b_t": B, "d_m": d, "v_h_v": VH,
        "rho_ohm_cm": 1.0, "carrier": carrier})
    if o:
        finite_close("  └ %s R_H(m³/C)=%s|VH|d/(IB)" % (carrier, "-" if sign < 0 else "+"),
                     o["data"].get("rh_m3_per_c"), sign * RH_mag)
        finite_close("  └ %s μ=|R_H-cm|/ρ=1000 cm²/(V·s)" % carrier,
                     o["data"].get("mu_cm2_vs"), 1000.0)
# 电子/空穴符号必须相反
oe = run("semi", {"op": "hall", "i_a": I, "b_t": B, "d_m": d, "v_h_v": VH, "carrier": "electron"})
oh = run("semi", {"op": "hall", "i_a": I, "b_t": B, "d_m": d, "v_h_v": VH, "carrier": "hole"})
check("semi:hall 电子/空穴 R_H 符号相反",
      oe.get("ok") and oh.get("ok") and oe["data"]["rh_m3_per_c"] < 0 < oh["data"]["rh_m3_per_c"])

# =====================================================================
# 8. semi:band polynomial 任意 E(k) 多项式
# =====================================================================
import constants as _c  # noqa: E402
q = _c.PHYS["q"]
m0 = _c.PHYS["m0"]
hbar = _c.PHYS["hbar"]
mass_const = hbar * hbar * (1e9 ** 2) / (q * m0)  # eV·nm^-2 → m*/m0 = mass_const / d²E/dk_nm²
mn_ref = mass_const / 1.0            # E_c=1.12+0.5 k² → d²=1
mp_ref = mass_const / 1.6            # E_v=-0.8 k² → d²=-1.6（空穴取正）
o = run_ok("semi:band polynomial 任意 E(k) 解析", "semi", {
    "op": "band", "mode": "polynomial", "ec_coeffs_ev": [1.12, 0.0, 0.5],
    "ev_coeffs_ev": [0.0, 0.0, -0.8], "k_range": [-1.0, 1.0]})
if o:
    d = o["data"]
    finite_close("  └ Eg=minEc−maxEv=1.12", d.get("bandgap_ev"), 1.12)
    finite_close("  └ mn*/m0=ħ²/(q m0·1.0·1e18)", d.get("mn_ratio_m0"), mn_ref)
    finite_close("  └ mp*/m0=ħ²/(q m0·1.6·1e18)", d.get("mp_ratio_m0"), mp_ref)
    check("  └ 极值 k≈0", abs(d.get("k_ec_min", 1)) < 1e-6 and abs(d.get("k_ev_max", 1)) < 1e-6)

# =====================================================================
# 9. semi:cmos_inverter VTC / 噪声容限
# =====================================================================
o = run_ok("semi:cmos_inverter 对称 VDD=5 解析对称性", "semi", {
    "op": "cmos_inverter", "vdd": 5.0, "vtn": 0.7, "vtp": 0.7,
    "kn": 1e-4, "kp": 1e-4})
if o:
    d = o["data"]
    finite_close("  └ VM=VDD/2=2.5", d.get("vm_v"), 2.5, rel=1e-6)
    finite_close("  └ NML=VIL−VOL≈2.05", d.get("nml_v"), 2.05, rel=1e-4)
    finite_close("  └ NMH=VOH−VIH≈2.05", d.get("nmh_v"), 2.05, rel=1e-4)
    finite_close("  └ 对称：VIL+VIH=VDD", d.get("vil_v", 0) + d.get("vih_v", 0), 5.0, rel=1e-4)
    # 独立手算 VM 处两管饱和电流（λ=0）
    in_sat = 0.5 * 1e-4 * (d["vm_v"] - 0.7) ** 2
    ip_sat = 0.5 * 1e-4 * (5.0 - d["vm_v"] - 0.7) ** 2
    check("  └ VM 处独立饱和电流 I_DN=I_DP", abs(in_sat - ip_sat) < 1e-12,
          "I=%.6g/%.6g" % (in_sat, ip_sat))
o = run_ok("semi:cmos_inverter 非对称 λ=0.1 KCL 残差独立对账", "semi", {
    "op": "cmos_inverter", "vdd": 3.3, "vtn": 0.6, "vtp": 0.7,
    "kn": 2e-4, "kp": 1e-4, "lambda": 0.1, "n_points": 21})
if o:
    d = o["data"]
    vin, vout = d["vm_v"], d["vout_at_vm_v"]
    vovn = vin - 0.6
    vsgp = 3.3 - vin
    vovp = vsgp - 0.7
    vsd = 3.3 - vout
    def idsat(beta, vov, vds):
        return 0.5 * beta * vov * vov * (1.0 + 0.1 * vds) if vds >= vov else beta * (vov * vds - 0.5 * vds * vds) * (1.0 + 0.1 * vds)
    i_n = idsat(2e-4, vovn, vout)
    i_p = idsat(1e-4, vovp, vsd)
    check("  └ 非对称 VTC VM 处 KCL 独立复算", abs(i_n - i_p) <= 1e-9 * max(i_n, i_p),
          "In=%.6g Ip=%.6g" % (i_n, i_p))

# =====================================================================
# 10. digital:msi_logic 74LS138 / 74LS151
# =====================================================================
o = run_ok("digital:msi_logic 74LS138 译码真值表", "digital", {
    "op": "msi_logic", "chip": "74ls138", "address": 5, "minterms": [1, 3, 5]})
if o:
    d = o["data"]
    want_y = [0 if i == 5 else 1 for i in range(8)]
    check("  └ 地址 5：仅 Y5=0（低有效 one-hot）", d.get("y") == want_y, d.get("y"))
    check("  └ 综合：NAND 输出 F=Σm(1,3,5)",
          d.get("f_table") == [1 if i in (1, 3, 5) else 0 for i in range(8)], d.get("f_table"))
o = run_ok("digital:msi_logic 74LS138 禁止态全高", "digital", {
    "op": "msi_logic", "chip": "74ls138", "enables": [1, 0, 1], "address": 2})
if o:
    check("  └ G2B=1 → Y0~Y7 全 1", o["data"].get("y") == [1] * 8, o["data"].get("y"))
o = run_ok("digital:msi_logic 74LS151 数据选择器", "digital", {
    "op": "msi_logic", "chip": "74ls151", "address": 6, "minterms": [0, 2, 6]})
if o:
    d = o["data"]
    check("  └ address=6 选中 D6=1 → Y=1, Y'=0", d.get("y") == 1 and d.get("ybar") == 0)
    check("  └ D0/D2/D6=1，其余 0", d.get("data") == [1, 0, 1, 0, 0, 0, 1, 0], d.get("data"))
run_err("digital:msi_logic 74LS151 data 与 minterms 不一致报错", "digital", {
    "op": "msi_logic", "chip": "74ls151", "data": [0] * 8, "minterms": [1]}, "不一致")

# =====================================================================
# 11. mcu:asm_delay 8051 / STC8H
# =====================================================================
o = run_ok("mcu:asm_delay mcs51 12MHz 单层循环 1+2N", "mcu", {
    "op": "asm_delay", "variant": "mcs51", "f_osc_hz": 12e6,
    "kind": "single_loop", "count": 250})
if o:
    finite_close("  └ cycles=501", o["data"].get("cycles"), 501.0)
    finite_close("  └ t=0.501ms", o["data"].get("delay_ms"), 0.501)
o = run_ok("mcu:asm_delay stc8h 24MHz 单层循环 3N", "mcu", {
    "op": "asm_delay", "variant": "stc8h", "f_osc_hz": 24e6,
    "kind": "single_loop", "count": 100})
if o:
    finite_close("  └ cycles=1+3×99+2=300", o["data"].get("cycles"), 300.0)
    finite_close("  └ t=300/24e6=12.5µs", o["data"].get("delay_us"), 12.5)
o = run_ok("mcu:asm_delay mcs51 嵌套循环解析", "mcu", {
    "op": "asm_delay", "variant": "mcs51", "f_osc_hz": 12e6,
    "kind": "nested_loop", "outer": 10, "inner": 200})
if o:
    finite_close("  └ cycles=1+10×(2×200+3)=4031", o["data"].get("cycles"), 4031.0)
o = run_ok("mcu:asm_delay stc8h 嵌套循环解析", "mcu", {
    "op": "asm_delay", "variant": "stc8h", "f_osc_hz": 24e6,
    "kind": "nested_loop", "outer": 10, "inner": 200})
if o:
    finite_close("  └ cycles=1+10×(1+(3×200−1))+(3×10−1)=6030", o["data"].get("cycles"), 6030.0)

# =====================================================================
# 12. 输出契约修补
# =====================================================================
o = run_ok("digital:kmap_minimize pos.clauses 是和项文本", "digital", {
    "op": "kmap_minimize", "vars": ["A", "B", "C", "D"],
    "minterms": [0, 2, 5, 7, 8, 10]})
if o:
    clauses = o["data"].get("pos", {}).get("clauses", [])
    ok = bool(clauses) and all(isinstance(c, str) and (" + " in c or c.strip("'") in "ABCD")
                               for c in clauses) and not any("*" in c for c in clauses)
    check("  └ clauses 为和项（含 +，不再输出乘积串）", ok, str(clauses))
    check("  └ pos.expr 由和项组成",
          "·" in o["data"].get("pos", {}).get("expr", "") and " + " in o["data"]["pos"]["expr"],
          o["data"].get("pos", {}).get("expr"))
o = run_ok("digital:gate_cost 单变量 C 直接连线", "digital", {
    "op": "gate_cost", "vars": ["C"], "minterms": [1]})
if o:
    impls = o["data"].get("implementations", [])
    ok = bool(impls) and all((x.get("gates"), x.get("levels")) == (0, 0) for x in impls)
    check("  └ F=C → 各实现 gates=0/levels=0", ok, str([(x.get("gates"), x.get("levels")) for x in impls]))
o = run_ok("process:ald sat_dose 半饱和锚点 θ(1)=0.5", "process", {
    "op": "ald", "gpc_nm": 0.1, "cycles": 500, "dose": 1.0, "sat_dose": 1.0})
if o:
    finite_close("  └ θ=1/(1+1)=0.5", o["data"].get("theta"), 0.5)
o = run_ok("process:ald dose=19·sat → θ=0.95", "process", {
    "op": "ald", "gpc_nm": 0.1, "cycles": 500, "dose": 19.0, "sat_dose": 1.0})
if o:
    finite_close("  └ θ=19/20=0.95", o["data"].get("theta"), 0.95)
o = run_ok("mcu:memory_map 接受 0x 十六进制字符串地址", "mcu", {
    "op": "memory_map", "addr": "0x20000010"})
if o:
    check("  └ 0x20000010 解码为 sram", o["data"].get("decoded_region") == "sram",
          o["data"].get("decoded_region"))
o = run_ok("mcu:interrupt stc8h 同优先级按固定向量排序", "mcu", {
    "op": "interrupt", "variant": "stc8h",
    "sources": [{"name": "UART4", "priority": 1}, {"name": "INT0", "priority": 1},
                {"name": "TIMER0", "priority": 1}]})
if o:
    check("  └ 响应顺序 INT0(vec 3)→TIMER0(vec 11)→UART4(vec 147)",
          o["data"].get("response_order") == ["INT0", "TIMER0", "UART4"],
          o["data"].get("response_order"))
run_err("mcu:interrupt 非法 variant 报错", "mcu", {
    "op": "interrupt", "variant": "pic16", "sources": [{"name": "INT0", "priority": 1}]},
    "variant")

print("=" * 72)
print("v3.8.7 独立解析对账：共 %d 项，失败 %d 项" % (CHECKS, len(FAILURES)))
for name in FAILURES:
    print("  失败：" + name)
sys.exit(1 if FAILURES else 0)
