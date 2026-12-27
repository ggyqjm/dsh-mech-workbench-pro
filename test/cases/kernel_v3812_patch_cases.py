#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.12 补丁独立解析对账：复测暴露的 3 个缺陷 + 6 类未覆盖考点。"""
import cmath
import json
import math
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
SCRIPTS = os.path.join(ROOT, "scripts")
CHECKS = 0
FAILURES = []
EPS0 = 8.854187817620389e-12
MU0 = 1.2566370614359172e-6


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-66s %s" % ("PASS" if ok else "FAIL", name, str(note)[:96]))


def close(a, b, rel=1e-9, abs_=1e-12):
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))


def run(kernel, spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 非单 JSON: %r" % (proc.stdout or proc.stderr)[:160]}
    return json.loads(lines[0])


def data(kernel, spec):
    out = run(kernel, spec)
    return out.get("data") if out.get("ok") else None


def cx(v):
    return complex(v.get("re", 0.0), v.get("im", 0.0))


print("== v3.8.12 补丁：复测缺陷与新考点 ==")

# 1. maxwell_boundary 含法向 E 不再误报，且输出介质 2 侧 E2
out = run("em", {"op": "maxwell_boundary", "er1": 1, "er2": 5, "e_components": [0, 0, 10],
                 "normal": "z", "direction": "-z"})
d = out.get("data") or {}
fd = d.get("field_decomposition") or {}
e2n = cx(fd.get("e2_normal", [{}])[2]) if fd.get("e2_normal") else None
check("maxwell_boundary 含法向 E：e2n=E1n·ε1/ε2=2 V/m", out["ok"] and e2n is not None and close(e2n.real, 2.0),
      e2n)
check("maxwell_boundary 含法向 E：无“法向 D 不连续”失败检查",
      out["ok"] and all(c["pass"] for c in out.get("checks", [])),
      [c["name"] for c in out.get("checks", []) if not c["pass"]])

# 2. plane_wave 给 gamma 时 η=jωμ/γ、H、Sav 一致
f = 1e9
gamma = complex(2.0, 8.0)
eta_exp = 1j * 2 * math.pi * f * MU0 / gamma
eamp = 25.0 * math.sqrt(2.0)
sav_exp = 0.5 * eamp * eamp * (eta_exp.real / abs(eta_exp) ** 2)
d = data("rf", {"op": "plane_wave", "f": f, "gamma": "2+8j", "e_components": [eamp, 0, 0]})
eta = cx(d["eta"]) if d else 0
hv = cx(d["h_phasor_v_m"][1]) if d else 0
check("plane_wave 给 gamma：η=jωμ/γ（928.90+232.23j Ω）",
      d and close(eta.real, eta_exp.real, 1e-9) and close(eta.imag, eta_exp.imag, 1e-9),
      "%s" % (eta,))
check("plane_wave 给 gamma：H_y=E_x/η", d and close(hv.real, (eamp / eta).real, 1e-9)
      and close(hv.imag, (eamp / eta).imag, 1e-9), hv)
check("plane_wave 给 gamma：Sav=½|E|²Re(1/η*)", d and close(d["s_avg_w_m2"], sav_exp, 1e-9),
      (d or {}).get("s_avg_w_m2"))
check("plane_wave 给 gamma：α=2、β=8、δ=0.5 m 保持正确",
      d and close(d["alpha_np_m"], 2) and close(d["beta_rad_m"], 8) and close(d["skin_depth_m"], 0.5),
      d and (d["alpha_np_m"], d["beta_rad_m"], d["skin_depth_m"]))

# 3. 复矢量平面波极化判定
d = data("rf", {"op": "plane_wave", "f": 1e9, "direction": "+z", "e_components": [1, "-1j", 0]})
check("plane_wave +z 复矢量 Δφ=−90° → 圆极化 RHCP",
      d and d["polarization_type"] == "圆极化" and d["handedness"] == "RHCP", d and d["polarization"])
d = data("rf", {"op": "plane_wave", "f": 1e9, "direction": "+x", "e_components": [0, 1, "-1j"]})
check("plane_wave +x 复矢量局部基自动映射 → RHCP",
      d and d["polarization_type"] == "圆极化" and d["handedness"] == "RHCP", d and d["handedness"])
d = data("rf", {"op": "plane_wave", "f": 1e9, "direction": "+y", "e_components": [1, 0, 1]})
check("plane_wave 复矢量同相 → 线极化、AR=null",
      d and d["polarization_type"] == "线极化" and d["axial_ratio"] is None, d and d["polarization_type"])

# 4. charged_cylinder 双介质 er_in / er_out
lam = 1e-9
d = data("em", {"op": "electrostatics", "kind": "charged_cylinder", "a": 0.1, "r": 0.05,
                "lambda": lam, "er_in": 4, "er_out": 1})
check("charged_cylinder 内区 er_in=4：E=λr/(2πε0·4·a²)",
      d and close(d["e"], lam * 0.05 / (2 * math.pi * EPS0 * 4 * 0.1 ** 2)), d and d["e"])
d = data("em", {"op": "electrostatics", "kind": "charged_cylinder", "a": 0.1, "r": 0.2,
                "lambda": lam, "er_in": 4, "er_out": 1})
check("charged_cylinder 外区 er_out=1：E=λ/(2πε0r)",
      d and close(d["e"], lam / (2 * math.pi * EPS0 * 0.2)), d and d["e"])

# 5. P7-四.1 均匀体电荷球壳 a<r<b 三段
a, b, rho = 0.1, 0.2, 1e-6
q_tot = rho * 4.0 / 3.0 * math.pi * (b ** 3 - a ** 3)
d = data("em", {"op": "electrostatics", "kind": "charged_shell", "a": a, "b": b, "rho_v": rho, "r": 0.05})
check("charged_shell r<a：E=0、φ 为常数正值", d and d["e"] == 0.0 and d["v"] > 0, d and (d["e"], d["v"]))
d_in = data("em", {"op": "electrostatics", "kind": "charged_shell", "a": a, "b": b, "rho_v": rho, "r": 0.15})
q_enc = rho * 4.0 / 3.0 * math.pi * (0.15 ** 3 - a ** 3)
check("charged_shell a<r<b：D=ρ(r³−a³)/(3r²)、E=D/ε0",
      d_in and close(d_in["d_c_m2"], q_enc / (4 * math.pi * 0.15 ** 2))
      and close(d_in["e"], q_enc / (4 * math.pi * EPS0 * 0.15 ** 2)), d_in and d_in["e"])
d_out = data("em", {"op": "electrostatics", "kind": "charged_shell", "a": a, "b": b, "rho_v": rho, "r": 0.3})
check("charged_shell r>b：E=Q_tot/(4πε0r²)、φ=Q_tot/(4πε0r)",
      d_out and close(d_out["e"], q_tot / (4 * math.pi * EPS0 * 0.3 ** 2))
      and close(d_out["v"], q_tot / (4 * math.pi * EPS0 * 0.3)), d_out and d_out["e"])
# φ 在 r=b 连续
check("charged_shell φ(b−)=φ(b+) 连续",
      close(d_in["v"] - q_tot / (4 * math.pi * EPS0 * (b ** 3 - a ** 3)) * ((b * b - 0.15 ** 2) / 2 + a ** 3 * (1 / b - 1 / 0.15)),
              q_tot / (4 * math.pi * EPS0 * b), 1e-9), "差异")

# 6. P16-四 厚壁空心导体
I = 10.0
aa, bb = 0.05, 0.1
J = I / (math.pi * (bb ** 2 - aa ** 2))
d = data("em", {"op": "magnetostatics", "kind": "hollow_cylinder", "a": aa, "b": bb, "i": I, "r": 0.025})
check("hollow_cylinder r<a：H=0、J壁=I/[π(b²−a²)]", d and d["h"] == 0.0 and close(d["j_a_m2"], J), d and d["j_a_m2"])
d = data("em", {"op": "magnetostatics", "kind": "hollow_cylinder", "a": aa, "b": bb, "i": I, "r": 0.075})
check("hollow_cylinder 壁内：H=J(r²−a²)/(2r)", d and close(d["h"], J * (0.075 ** 2 - aa ** 2) / (2 * 0.075)), d and d["h"])
d = data("em", {"op": "magnetostatics", "kind": "hollow_cylinder", "a": aa, "b": bb, "i": I, "r": 0.2})
check("hollow_cylinder 外部：H=I/(2πr)", d and close(d["h"], I / (2 * math.pi * 0.2)), d and d["h"])

# 7. P12-三.2 同轴径向场 Ic/Id
e0 = 1e4
om = 1e5
sigma = 1e-4
er = 2.0
L = 0.5
r_pt = 0.02
d = data("em", {"op": "field_relations", "kind": "radial_coax_current", "e0": e0, "omega_rad_s": om,
                "sigma": sigma, "er": er, "length_m": L, "r_m": r_pt})
ic_exp = 2 * math.pi * L * sigma * e0
id_exp = 2 * math.pi * L * om * EPS0 * er * e0
check("radial_coax_current Ic=2πLσE0", d and close(d["ic_peak_a"], ic_exp), d and d["ic_peak_a"])
check("radial_coax_current Id=2πLωεE0 且 Id/Ic=ωε/σ",
      d and close(d["id_peak_a"], id_exp) and close(d["id_over_ic"], om * EPS0 * er / sigma), d and d["id_peak_a"])
check("radial_coax_current 局域 Jc=σE0/ρ、Jd=ωεE0/ρ",
      d and close(d["jc_peak_a_m2"], sigma * e0 / r_pt) and close(d["jd_peak_a_m2"], om * EPS0 * er * e0 / r_pt),
      d and d["jc_peak_a_m2"])

# 8. P8-三.3 正弦空间变化磁场
b0, kk, y1, y2, xl = 1.0, 5e-3, 0.0, 1.0, 2.0
d = data("em", {"op": "field_relations", "kind": "nonuniform_magnetic_field", "b0": b0, "k": kk,
                "y1": y1, "y2": y2, "x_length": xl})
phi_exp = xl * b0 / kk * (math.cos(kk * y1) - math.cos(kk * y2))
circ_exp = xl * b0 * (math.sin(kk * y1) - math.sin(kk * y2))
check("nonuniform_magnetic_field Φ=L B0/k[cos(ky1)−cos(ky2)]", d and close(d["phi_wb"], phi_exp), d and d["phi_wb"])
check("nonuniform_magnetic_field ∮B·dl=L B0[sin(ky1)−sin(ky2)]", d and close(d["line_integral_b_t_m"], circ_exp), d and d["line_integral_b_t_m"])

# 9. P13-三.2 一维泊松方程
rho_p, er_p, dd, phi0, phid, xx = 1e-6, 1.0, 0.01, 0.0, 0.0, 0.005
d = data("em", {"op": "field_relations", "kind": "poisson_1d", "rho_v": rho_p, "er": er_p,
                "length_m": dd, "phi0": phi0, "phi_d": phid, "x_m": xx})
Acoef = (phid - phi0) / dd + rho_p * dd / (2 * EPS0 * er_p)
phi_exp = -rho_p * xx * xx / (2 * EPS0 * er_p) + Acoef * xx + phi0
e_exp = rho_p * xx / (EPS0 * er_p) - Acoef
check("poisson_1d Φ(x)=−ρx²/(2ε)+Ax+B", d and close(d["phi_v"], phi_exp), d and d["phi_v"])
check("poisson_1d E_x=ρx/ε−A=−dΦ/dx", d and close(d["e_x_v_m"], e_exp), d and d["e_x_v_m"])

# 10. P15-三.3 互易无耗反求未知 S 元
# 只给 S11=0.5 的无耗互易网络可解：|S21|=|S12|=√0.75、S22=−S11*=−0.5
d = data("rf", {"op": "s_params", "s11": "0.5", "reciprocal": True, "lossless": True})
s21 = cx(d["s21"]) if d else 0
check("s_params 仅给 S11=0.5：无耗互易反求 |S21|=√(1−|S11|²)、S22=−S11*",
      d and close(abs(s21), math.sqrt(0.75), 1e-9) and close(cx(d["s22"]).real, -0.5, 1e-9)
      and set(d["solved_missing"]) == {"s21", "s12", "s22"},
      d and (d["s21"], d["s22"]))
# 同时硬指定 S11=0.5 与 S22=0 的无耗互易网络物理上不存在（无耗互易要求 S22=−S11*），必须报错
d_bad = run("rf", {"op": "s_params", "s11": "0.5", "s22": "0", "reciprocal": True, "lossless": True})
check("s_params S11=0.5、S22=0 与 lossless+reciprocal 矛盾必报错",
      d_bad.get("ok") is False and "矛盾" in str(d_bad.get("error", "")),
      str(d_bad.get("error", ""))[:80])
d = data("rf", {"op": "s_params", "s11": "0.5", "s21": "0.8660254037844j", "reciprocal": True, "lossless": True})
s22 = cx(d["s22"]) if d else 0
check("s_params 给 S11、S21：反求 S12=S21、S22=−S11*S21/S21*",
      d and close(abs(cx(d["s12"]) - cx(d["s21"])), 0.0, abs_=1e-12) and close(s22.real, 0.5, 1e-6),
      d and d["s22"])

# 11. 第二轮复测补漏：静场切向 E、rho(x)=x、时变非均匀磁场、仅 S11 反求
d = data("em", {"op": "maxwell_boundary", "er1": 1, "er2": 5, "e_components": [10, 40, 50],
                "normal": "x"})
if d and d.get("field_decomposition"):
    e2 = [cx(c) for c in d["field_decomposition"]["e2_components"]]
    check("maxwell_boundary 默认 static：E1=(10,40,50)→E2=(2,40,50)",
          close(e2[0].real, 2.0) and close(e2[1].real, 40.0) and close(e2[2].real, 50.0),
          [c.real for c in e2])
else:
    check("maxwell_boundary 默认 static：E1=(10,40,50)→E2=(2,40,50)", False, d)

d = data("em", {"op": "field_relations", "kind": "poisson_1d", "rho_expr": "x", "er": 1,
                "length_m": 1, "phi0": 0, "phi_d": 0, "x_m": 0.5})
check("poisson_1d 支持 rho_expr=\"x\"（sympy 双积分）",
      d and close(d["phi_v"], (1 / (6 * EPS0)) * 0.5 * (1 - 0.25)) and close(d["e_x_v_m"], (1 / (6 * EPS0)) * (3 * 0.25 - 1)),
      d and d["phi_v"])

# P8-三.3 独立推导（∇×H=ε∂E/∂t，不使用 Faraday E_z 公式）：
# B_x=B0 sin(ky)cosωt，H_x=B_x/μ；E_z=−B0*k/(ωμε)cos(ky)sinωt
b0_n = 0.003; k_n = 5e-3; om_n = 2e5; mu_n = 5e-6; eps_n = 8e-12; t_n = 2e-6
y1_n = 0.0; y2_n = 100.0
phi0_n = 0.0202121
L_n = phi0_n * k_n / (b0_n * (math.cos(k_n * y1_n) - math.cos(k_n * y2_n)))
ez_amp_exp = -b0_n * k_n / (om_n * mu_n * eps_n)
emf_amp_exp = -(b0_n * k_n * L_n / (om_n * mu_n * eps_n)) * (math.cos(k_n * y1_n) - math.cos(k_n * y2_n))
raw_n = run("em", {"op": "field_relations", "kind": "nonuniform_magnetic_field", "b0": b0_n, "k": k_n,
                   "y1": y1_n, "y2": y2_n, "x_length": L_n, "omega_rad_s": om_n, "t_s": t_n,
                   "eps": eps_n, "mu": mu_n, "y_m": 0.0})
d = raw_n.get("data") if raw_n.get("ok") else None
check("nonuniform_magnetic_field 题面路线：E_z 幅值=−B0k/(ωμε)=−1.875×10⁶ V/m",
      d and close(d["e_z_amplitude_v_m"], ez_amp_exp, 1e-9), d and d["e_z_amplitude_v_m"])
check("nonuniform_magnetic_field 题面路线：E_z(2μs)=−730159.4 V/m",
      d and close(d["e_z_at_t_v_m"], ez_amp_exp * math.sin(om_n * t_n), 1e-9), d and d["e_z_at_t_v_m"])
check("nonuniform_magnetic_field 题面路线：Φ(t)=0.0186166 Wb",
      d and close(d["flux_at_t_wb"], phi0_n * math.cos(om_n * t_n), 1e-9), d and d["flux_at_t_wb"])
check("nonuniform_magnetic_field 题面路线：∮E·dl=−63162.8 sinωt → −24596.8 V",
      d and close(d["emf_amplitude_v"], emf_amp_exp, 1e-9)
      and close(d["emf_v"], emf_amp_exp * math.sin(om_n * t_n), 1e-9), d and d["emf_v"])
check("nonuniform_magnetic_field 数据不自洽：k²/(ω²με)=15.625，faraday_emf=+1574.19 V 且给 warning",
      d and close(d["dispersion_ratio_k2_over_w2_mu_eps"], 15.625, 1e-9)
      and d["route_consistent"] is False
      and close(d["faraday_emf_v"], om_n * phi0_n * math.sin(om_n * t_n), 1e-9)
      and any("k²/(ω²με)=15.625" in w for w in (raw_n.get("warnings") or [])),
      raw_n.get("warnings"))
d2 = data("em", {"op": "field_relations", "kind": "nonuniform_magnetic_field", "b0": b0_n, "k": k_n,
                 "y1": y1_n, "y2": y2_n, "x_length": L_n, "omega_rad_s": om_n, "t_s": t_n,
                 "er": eps_n / EPS0, "mur": mu_n / 5e-7 / (4 * math.pi) if False else mu_n / 1.2566370614359172e-6})
check("nonuniform_magnetic_field er/mur 与 eps/mu 结果一致",
      d2 and close(d2["e_z_amplitude_v_m"], ez_amp_exp, 1e-9)
      and close(d2["emf_v"], emf_amp_exp * math.sin(om_n * t_n), 1e-9), d2 and d2["e_z_amplitude_v_m"])

d = data("rf", {"op": "s_params", "s11": "0.7071067811865476", "reciprocal": True, "lossless": True})
check("s_params 仅给 S11=1/√2：给出 ± 两组符号解",
      d and len(d.get("solutions") or []) == 2
      and close(abs(cx(d["solutions"][0]["s21"])), math.sqrt(0.5))
      and close(abs(cx(d["solutions"][1]["s21"])), math.sqrt(0.5))
      and close(cx(d["s22"]).real, -math.sqrt(0.5)), d and d.get("solutions"))

print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", "; ".join(FAILURES))
    sys.exit(1)