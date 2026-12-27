#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.12 独立解析对账门：历年卷暴露的输入缺口与静场/矢量分析/场关系补齐。"""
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


def check(name, ok, note=""):
    global CHECKS
    CHECKS += 1
    if not ok:
        FAILURES.append(name)
    print("%-4s %-64s %s" % ("PASS" if ok else "FAIL", name, str(note)[:96]))


def close(a, b, rel=1e-7, abs_=1e-12):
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


EPS0 = 8.854187817620389e-12
MU0 = 1.2566370614359172e-6
ETA0 = math.sqrt(MU0 / EPS0)

print("== v3.8.12 历年卷缺口补齐独立复算 ==")

# 1. transmission_line：v_min 反推 |V+| 与 PL
z0, zl = 50.0, 102.2
gamma = (zl - z0) / (zl + z0)
vmin = 1.0
vplus = vmin / (1.0 - gamma)
p_load = vplus ** 2 / (2 * z0) * (1 - gamma ** 2)
d = data("rf", {"op": "transmission_line", "z0": z0, "zl": zl, "f": 1e9, "er": 1,
                "length": 0.1, "v_min": vmin})
check("transmission_line v_min → |V+|=Vmin/(1−|Γ|)", d and close(d["v_plus_m"], vplus)
      and close(d["v_min_m"], vmin), "V+=%.6g" % (d or {}).get("v_plus_m", 0))
check("transmission_line PL=|V+|²(1−|Γ|²)/(2Z0)", d and close(d["p_load_w"], p_load),
      "PL=%.6g W" % (d or {}).get("p_load_w", 0))
out = run("rf", {"op": "transmission_line", "z0": 50, "zl": 100, "f": 1e9,
                 "length": 0.1, "v_min": 1, "v_plus": 1})
check("transmission_line v_min 与 v_plus 同给报错", (not out["ok"]) and "任选其一" in out.get("error", ""),
      out.get("error"))

# 2. plane_wave：双分量复振幅、给定 gamma、初相
spec = {"op": "plane_wave", "f": 1e9, "direction": "+y", "e_components": ["-25j", 0, 25]}
d = data("rf", spec)
check("plane_wave 复矢量 E=[−j25,0,25]：|E|=25√2", d and close(d["e0_v_m"], 25 * math.sqrt(2)), d and d["e0_v_m"])
check("plane_wave 复矢量 Sav=|E|²/(2η0)", d and close(d["s_avg_w_m2"], 25 * 25 * 2 / (2 * ETA0)), d and d["s_avg_w_m2"])
if d:
    ev = [c["re"] + 1j * c["im"] for c in d["e_phasor_v_m"]]
    hv = [c["re"] + 1j * c["im"] for c in d["h_phasor_v_m"]]
    # k=+y: H=k×E/η=(25, 0, j25)/η
    exp_h = [25 / ETA0, 0, 1j * 25 / ETA0]
    check("plane_wave k=+y 时 H=y×E/η 三分量正确",
          all(abs(hv[i] - exp_h[i]) < 1e-9 for i in range(3)), [round(abs(v), 6) for v in hv])
out = run("rf", {"op": "plane_wave", "f": 1e9, "e_components": [0, 0, 1]})
check("plane_wave 复矢量含纵向分量报错（E⊥k）", (not out["ok"]) and "垂直" in out.get("error", ""), out.get("error"))
d = data("rf", {"op": "plane_wave", "f": 100, "gamma": "30+40j"})
check("plane_wave 给定 gamma 覆盖 α/β", d and close(d["alpha_np_m"], 30) and close(d["beta_rad_m"], 40)
      and close(d["wavelength_m"], 2 * math.pi / 40) and d["gamma_source"] == "given",
      d and (d["alpha_np_m"], d["beta_rad_m"]))
d = data("rf", {"op": "plane_wave", "f": 1e9, "e0": 5, "direction": "+z", "phi0_deg": 90})
if d:
    e = d["e_phasor_v_m"]
    check("plane_wave phi0_deg=90° → E_x=j5", close(e[0]["re"], 0, abs_=1e-9) and close(e[0]["im"], 5)
          and "+90°" in d["s_instant_expr"], (e[0]["re"], e[0]["im"]))

# 3. normal_incidence：direction=-x + pol_axis=z
d = data("rf", {"op": "normal_incidence", "e0": 5, "f": 1e9, "pec": True,
                "direction": "-x", "pol_axis": "z"})
if d:
    inc_e = [c["re"] + 1j * c["im"] for c in d["incident_e_phasor_v_m"]]
    inc_h = [c["re"] + 1j * c["im"] for c in d["incident_h_phasor_v_m"]]
    ref_e = [c["re"] + 1j * c["im"] for c in d["reflected_e_phasor_v_m"]]
    tot_h = [c["re"] + 1j * c["im"] for c in d["h_phasor_v_m"]]
    # k=-x, E=+z => H=k×E/η=(-x)×z/η=+y/η
    check("normal_incidence -x 入射 E=z、H=+y",
          abs(inc_e[2] - 5) < 1e-12 and abs(inc_h[1] - 5 / ETA0) < 1e-9,
          "E=%s H=%s" % (inc_e, inc_h))
    check("normal_incidence PEC 反射 E=−z、总 H 加倍 +y",
          abs(ref_e[2] + 5) < 1e-12 and abs(tot_h[1] - 10 / ETA0) < 1e-9, "Htot=%s" % tot_h)
    check("normal_incidence 输出 direction/k_hat/e_axis/h_axis",
          d["direction"] == "-x" and d["k_hat"] == [-1, 0, 0] and d["e_axis"] == "z" and d["h_axis"] == "y",
          (d["e_axis"], d["h_axis"]))
d = data("rf", {"op": "normal_incidence", "e0": 5, "f": 1e9, "er1": 1, "er2": 4, "pec": False})
check("normal_incidence 标量 Γ=(2−1)/(2+1)=1/3 不回退", d and close(d["gamma_mag"], 1 / 3), d and d["gamma_mag"])

# 4. 静电场：均匀带电球/介质球/同心球壳/线电荷/带电圆柱/ρ=k/r/线电荷镜像
q = 1e-9
a = 0.1
d = data("em", {"op": "electrostatics", "kind": "uniform_sphere", "q": q, "a": a, "r": 0.05})
check("均匀带电球内 r=a/2：E=Qr/(4πεa³)", d and close(d["e"], q * 0.05 / (4 * math.pi * EPS0 * a ** 3)),
      d and d["e"])
check("均匀带电球内电位 V=Q(3a²−r²)/(8πεa³)",
      d and close(d["v"], q * (3 * a * a - 0.05 ** 2) / (8 * math.pi * EPS0 * a ** 3)), d and d["v"])
d = data("em", {"op": "electrostatics", "kind": "uniform_sphere", "q": q, "a": a, "r": 0.2})
check("均匀带电球外 r=2a：E=Q/(4πεr²)、V=Q/(4πεr)",
      d and close(d["e"], q / (4 * math.pi * EPS0 * 0.2 ** 2)) and close(d["v"], q / (4 * math.pi * EPS0 * 0.2)),
      d and d["e"])
d = data("em", {"op": "electrostatics", "kind": "dielectric_sphere", "q": q, "a": a, "r": 0.05,
                "er_in": 4, "er_out": 1})
check("介质球 er_in=4：球内 E=Qr/(4πε0·4·a³)",
      d and close(d["e"], q * 0.05 / (4 * math.pi * EPS0 * 4 * a ** 3)), d and d["e"])
out = run("em", {"op": "electrostatics", "kind": "uniform_sphere", "a": 0.1, "r": 0.05})
check("均匀带电球缺 q/rho_v 报错（不再静默当导体球）", not out["ok"] and "q" in out.get("error", ""), out.get("error"))
d = data("em", {"op": "electrostatics", "kind": "concentric_shells", "a": 0.1, "b": 0.2,
                "q1": 1e-9, "q2": -2e-9, "r": 0.05})
check("同心球壳 r<a：E=0、φ=q1/(4πεa)+q2/(4πεb)",
      d and d["e"] == 0.0 and close(d["v"], 1e-9 / (4 * math.pi * EPS0 * 0.1) - 2e-9 / (4 * math.pi * EPS0 * 0.2)),
      d and d["v"])
d = data("em", {"op": "electrostatics", "kind": "concentric_shells", "a": 0.1, "b": 0.2,
                "q1": 1e-9, "q2": -2e-9, "r": 0.15})
check("同心球壳 a<r<b：E=q1/(4πεr²)", d and close(d["e"], 1e-9 / (4 * math.pi * EPS0 * 0.15 ** 2)), d and d["e"])
d = data("em", {"op": "electrostatics", "kind": "concentric_shells", "a": 0.1, "b": 0.2,
                "q1": 1e-9, "q2": -2e-9, "r": 0.3})
check("同心球壳 r>b：E=(q1+q2)/(4πεr²)", d and close(d["e"], -1e-9 / (4 * math.pi * EPS0 * 0.3 ** 2)), d and d["e"])
lam = 1e-9
d = data("em", {"op": "electrostatics", "kind": "line_charge", "lambda": lam, "r": 0.1, "r0": 1.0})
check("无限长线电荷 E=λ/(2πεr)、φ=λ/(2πε)ln(r0/r)",
      d and close(d["e"], lam / (2 * math.pi * EPS0 * 0.1))
      and close(d["v"], lam / (2 * math.pi * EPS0) * math.log(1.0 / 0.1)), d and d["e"])
d = data("em", {"op": "electrostatics", "kind": "charged_cylinder", "lambda": lam, "R": 0.1, "r": 0.05, "r0": 1.0})
check("均匀带电圆柱内 r=R/2：E=λR/4πεR²? 应为 λr/(2πεR²)",
      d and close(d["e"], lam * 0.05 / (2 * math.pi * EPS0 * 0.1 ** 2)), d and d["e"])
d = data("em", {"op": "electrostatics", "kind": "charged_cylinder", "lambda": lam, "R": 0.1, "r": 0.2, "r0": 1.0})
check("均匀带电圆柱外 E=λ/(2πεr)", d and close(d["e"], lam / (2 * math.pi * EPS0 * 0.2)), d and d["e"])
k = 1e-9
d = data("em", {"op": "electrostatics", "kind": "rho_k_over_r", "a": 0.1, "b": 0.2, "k": k, "r": 0.15})
check("ρ=k/r 球壳内 E=k(r²−a²)/(2εr²)",
      d and close(d["e"], k * (0.15 ** 2 - 0.1 ** 2) / (2 * EPS0 * 0.15 ** 2)), d and d["e"])
check("ρ=k/r 球壳总电荷 Q=2πk(b²−a²)", d and close(d["q_total_c"], 2 * math.pi * k * (0.2 ** 2 - 0.1 ** 2)), d and d["q_total_c"])
d = data("em", {"op": "image_method", "kind": "line", "lambda": lam, "h": 0.1, "rho": 0.1, "z": 0.0})
check("镜像法线电荷 z=0：φ=0，E_ρ=0（切向）",
      d and abs(d["v"]) < 1e-15 and abs(d["e_rho_v_m"]) < 1e-15 and close(d["force_per_length_n_m"], lam ** 2 / (4 * math.pi * EPS0 * 0.1)),
      d and d["force_per_length_n_m"])

# 5. 恒定磁场：轴线线电流、mu 绝对磁导率、同轴/平行/圆环/面电流
i = 10.0
R = 0.1
r = 0.05
d = data("em", {"op": "magnetostatics", "kind": "axis_line", "i": i, "R": R, "r": r, "mu_r": 1})
check("轴线线电流 r=R/2：H=I/(2πr)=31.831 A/m（非均匀体电流）",
      d and close(d["h"], i / (2 * math.pi * r)), d and d["h"])
d2 = data("em", {"op": "magnetostatics", "kind": "cylinder", "current_distribution": "line", "i": i, "R": R, "r": r})
check("current_distribution=line 与 axis_line 一致", d2 and d and close(d2["h"], d["h"]), d2 and d2["h"])
d3 = data("em", {"op": "magnetostatics", "kind": "cylinder", "i": i, "R": R, "r": r})
check("均匀体电流 r=R/2：H=Ir/(2πR²)=I/(4πR)（旧口径保留）", d3 and close(d3["h"], i * r / (2 * math.pi * R * R)), d3 and d3["h"])
check("轴线线电流 / 均匀体电流在 r=R/2 相差 4 倍", d and d3 and close(d["h"] / d3["h"], 4.0), d and d3 and d["h"] / d3["h"])
mu_val = MU0 * 100.0
out = run("em", {"op": "magnetostatics", "kind": "wire", "i": i, "r": 0.1, "mu": mu_val})
check("magnetostatics 绝对 mu 生效（相当于 mu_r=100）",
      out["ok"] and close(out["data"]["b"], mu_val * i / (2 * math.pi * 0.1)) and close(out["data"]["mu_r"], 100),
      out.get("data", {}).get("b"))
d = data("em", {"op": "magnetostatics", "kind": "coax", "i": i, "a": 0.05, "b": 0.2, "r": 0.1})
check("同轴电缆介质区 H=I/(2πr)", d and close(d["h"], i / (2 * math.pi * 0.1)), d and d["h"])
d = data("em", {"op": "magnetostatics", "kind": "coax", "i": i, "a": 0.05, "b": 0.2, "r": 0.3})
check("同轴电缆外部 H=0（外导体返回电流）", d and d["h"] == 0.0, d and d["h"])
d = data("em", {"op": "magnetostatics", "kind": "parallel_wires", "i": i, "d": 0.2, "x": 0.1, "a": 0.05})
check("平行双线等量反向中点 H=I/(πd/2)=2I/(πd)", d and close(d["h"], 2 * i / (math.pi * 0.2)), d and d["h"])
check("双线回路 L'=μ0/π·arcosh(d/2a)",
      d and close(d["l_per_m_h_m"], MU0 / math.pi * math.acosh(0.2 / 0.1)), d and d["l_per_m_h_m"])
d = data("em", {"op": "magnetostatics", "kind": "loop", "i": i, "R": 0.1})
check("圆环中心 H=I/(2R)=50 A/m", d and close(d["h"], 50.0), d and d["h"])
d = data("em", {"op": "magnetostatics", "kind": "surface_cylinder", "i": i, "R": 0.1, "r": 0.05})
check("空心面电流圆柱内 H=0", d and d["h"] == 0.0, d and d["h"])
d = data("em", {"op": "magnetostatics", "kind": "surface_cylinder", "i": i, "R": 0.1, "r": 0.2})
check("空心面电流圆柱外 H=I/(2πr)", d and close(d["h"], i / (2 * math.pi * 0.2)), d and d["h"])

# 6. 矢量分析
d = data("em", {"op": "vector_calculus", "kind": "divergence", "F": ["x*y", "y*z", "z*x"], "point": [1, 2, 3]})
check("散度 div(xy,yz,zx)=x+y+z，点(1,2,3)=6", d and close(d["value"], 6.0), d and d["value"])
d = data("em", {"op": "vector_calculus", "kind": "curl", "F": ["-y", "x", "0"]})
check("旋度 curl(-y,x,0)=(0,0,2)", d and d["expr"] == ["0", "0", "2"], d and d["expr"])
d = data("em", {"op": "vector_calculus", "kind": "gradient", "f": "x^2+y*z", "point": [1, 2, 3]})
check("梯度 grad(x²+yz) 在 (1,2,3)=(2,3,2)", d and d["value"] == [2.0, 3.0, 2.0], d and d["value"])
d = data("em", {"op": "vector_calculus", "kind": "directional_derivative", "f": "x^2+y^2",
                "direction": [1, 1, 0], "point": [1, 2, 0]})
check("方向导数 f=x²+y² 沿 (1,1,0) 在 (1,2)=6/√2=4.2426", d and close(d["value"], 6 / math.sqrt(2)), d and d["value"])
d = data("em", {"op": "vector_calculus", "kind": "laplacian", "f": "x^2+y^2+z^2"})
check("拉普拉斯 ∇²(x²+y²+z²)=6", d and d["expr"] == "6", d and d["expr"])
d = data("em", {"op": "vector_calculus", "kind": "identity", "f": "x^2*y+z", "F": ["x*y", "y*z", "z*x"]})
check("恒等式 ∇×∇φ=0、∇·∇×A=0", d and d["curl_grad_is_zero"] and d["div_curl_is_zero"], d and (d["curl_grad"], d["div_curl"]))

# 7. 场关系
d = data("em", {"op": "field_relations", "kind": "displacement_current", "e_v_m": 10, "f_hz": 1e9, "er": 1})
check("位移电流 Jd=ωε0E=0.556325 A/m²", d and close(d["jd_peak_a_m2"], 2 * math.pi * 1e9 * EPS0 * 10), d and d["jd_peak_a_m2"])
d = data("em", {"op": "field_relations", "kind": "magnetic_flux", "b_t": 0.5, "area_m2": 0.1, "theta_deg": 60})
check("磁通 Φ=BScos60°=0.025 Wb", d and close(d["phi_wb"], 0.025), d and d["phi_wb"])
d = data("em", {"op": "field_relations", "kind": "line_integral", "e_v_m": 10, "length_m": 0.2})
check("线积分 ∫E·dl=2 V", d and close(d["line_integral_v"], 2.0), d and d["line_integral_v"])
d = data("em", {"op": "field_relations", "kind": "relaxation_time", "er": 80, "sigma": 1e-4})
check("弛豫时间 τ=ε0εr/σ=7.08335e-6 s，5τ=35.4168e-6 s", d and close(d["tau_s"], 80 * EPS0 / 1e-4)
      and close(d["five_tau_s"], 5 * 80 * EPS0 / 1e-4), d and d["tau_s"])

# 8. 边界条件场矢量分解、同轴能流、驻波 sin/cos
d = data("em", {"op": "maxwell_boundary", "er1": 1, "er2": 4, "e_components": [3, 0, 4],
                "normal": "z", "direction": "-z"})
fd = (d or {}).get("field_decomposition") or {}
check("边界条件：E 分解 En=4z、Et=3x，H=y 切向",
      close(fd.get("e_normal_mag", -1), 4) and close(fd.get("e_tangential_mag", -1), 3)
      and close(fd.get("h_normal_mag", -1), 0), fd.get("e_normal_mag"))
d = data("em", {"op": "field_relations", "kind": "coax_poynting", "v": 10, "i": 2,
                "a": 0.01, "b": 0.05, "r": 0.02})
check("同轴能流：S=VI/(2πr²ln(b/a))、截面功率=VI=20 W",
      d and close(d["s_mag_w_m2"], 20 / (2 * math.pi * 0.02 ** 2 * math.log(5)))
      and close(d["p_integral_w"], 20), d and d["s_mag_w_m2"])
d = data("em", {"op": "field_relations", "kind": "standing_wave", "v_plus": 1, "v_minus": 1,
                "beta_rad_m": 2})
check("驻波分解：V−=V+ → A=2、B=0（纯余弦）",
      d and close(d["A"]["re"], 2) and abs(d["B"]["re"]) < 1e-12 and abs(d["B"]["im"]) < 1e-12,
      d and d["A"])
d = data("em", {"op": "field_relations", "kind": "standing_wave", "v_plus": 1, "v_minus": -1,
                "beta_rad_m": 2})
check("驻波分解：V−=−V+ → A=0、B=−2j（纯正弦）",
      d and abs(d["A"]["re"]) < 1e-12 and close(d["B"]["im"], -2), d and d["B"])

print("\n%d checks, %d failures" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", "; ".join(FAILURES))
    sys.exit(1)