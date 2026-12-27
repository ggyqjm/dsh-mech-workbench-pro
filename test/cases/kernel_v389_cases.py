#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""v3.8.9 独立解析对账门：耦合器 s41、S 参数无耗 |S21|、点电荷电通量、
复振幅矢量/瞬时坡印廷表达式、知识库别名检索。"""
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
    print("%-4s %-66s %s" % ("PASS" if ok else "FAIL", name, str(note)[:90]))


def close(a, b, rel=1e-6, abs_=1e-9):
    return abs(float(a) - float(b)) <= max(abs_, rel * max(abs(float(b)), 1e-300))


def run(kernel, spec):
    proc = subprocess.run(
        [sys.executable, os.path.join(SCRIPTS, kernel + ".py"), "--spec-json",
         json.dumps(spec, ensure_ascii=False)],
        capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln for ln in (proc.stdout or "").strip().splitlines() if ln.strip()]
    if len(lines) != 1:
        return {"ok": False, "error": "stdout 不是单 JSON（%d 行）" % len(lines)}
    try:
        return json.loads(lines[0])
    except Exception as exc:
        return {"ok": False, "error": "JSON 解析失败：%s" % exc}


def ok_data(name, kernel, spec, warn=False):
    out = run(kernel, spec)
    if not out.get("ok"):
        check(name, False, "内核报错：%s" % str(out.get("error"))[:100])
        return None
    bad = [c for c in out.get("checks", []) if not c.get("pass")]
    if bad:
        check(name, False, "checks 未过：%s" % json.dumps(bad, ensure_ascii=False)[:100])
        return None
    if (not warn) and out.get("warnings"):
        check(name, False, "意外告警：%s" % str(out.get("warnings"))[:100])
        return None
    return out.get("data") or {}


def expect_err(name, kernel, spec, needle):
    out = run(kernel, spec)
    good = (not out.get("ok")) and needle.lower() in str(out.get("error", "")).lower()
    check(name, good, out.get("error", "") if not good else "按预期报错")


# 1. 定向耦合器：s31_mag / s41_mag 直接反算 C/D/I
d = ok_data("耦合器 s41=0.01,s31=0.1 可算", "rf",
            {"op": "directional_coupler", "s31_mag": 0.1, "s41_mag": 0.01})
if d:
    check("C=20 dB", close(d["coupling_db"], 20.0), d["coupling_db"])
    check("D=20log10(0.1/0.01)=20 dB", close(d["directivity_db"], 20.0), d["directivity_db"])
    check("I=-20log10(0.01)=40 dB", close(d["isolation_db"], 40.0), d["isolation_db"])
    check("s41_mag 原样回填", close(d["s41_mag"], 0.01), d["s41_mag"])
    check("through_voltage=sqrt(1-0.01-0.0001)",
          close(d["through_voltage_ratio"], math.sqrt(1 - 0.1 ** 2 - 0.01 ** 2)),
          d["through_voltage_ratio"])
expect_err("s41>s31 报错", "rf",
           {"op": "directional_coupler", "s31_mag": 0.1, "s41_mag": 0.2}, "s41")
expect_err("s41 与 directivity_db 冲突报错", "rf",
           {"op": "directional_coupler", "s31_mag": 0.1, "s41_mag": 0.01, "directivity_db": 25}, "不一致")

# 2. S 参数：无耗互易 |S21|=sqrt(1-|S11|^2)
d = ok_data("S 参数 s11=0.5 无耗 |S21|", "rf",
            {"op": "s_params", "s11": "0.5", "s12": "0.6", "s21": "0.6", "s22": "0"}, warn=True)
if d:
    exp = math.sqrt(0.75)
    check("s21_mag_if_lossless=sqrt(0.75)", close(d["s21_mag_if_lossless"], exp), d["s21_mag_if_lossless"])
    check("lossless_reciprocal_s21_mag=sqrt(0.75)",
          close(d["lossless_reciprocal_s21_mag"], exp), d["lossless_reciprocal_s21_mag"])
    check("s21_mag_if_lossless_reciprocal=sqrt(0.75)",
          close(d["s21_mag_if_lossless_reciprocal"], exp), d["s21_mag_if_lossless_reciprocal"])
d = ok_data("S 参数实际无耗互易 |S21|=1", "rf",
            {"op": "s_params", "s11": "0", "s12": "0-1j", "s21": "0-1j", "s22": "0"})
if d:
    check("实际无耗互易 |S21|=1", close(d["s21_mag_if_lossless"], 1.0), d["s21_mag_if_lossless"])

# 3. 点电荷电通量 Φe=q/ε0
d = ok_data("点电荷电通量", "em", {"op": "electrostatics", "kind": "point", "q": 1e-9, "r": 0.1})
if d:
    phi = 1e-9 / 8.8541878128e-12
    check("flux_e=q/eps0=112.941", close(d["flux_e"], phi), d["flux_e"])
    # ∮E·dS=q/ε0（V·m）与 ∮D·dS=q（C）单位不同：flux_e_c 必须是库仑，不能与 phi_e 同值
    check("phi_e/flux_e_c 分口径同步：phi_e=flux_e=q/ε0，flux_e_c=∮D·dS=q",
          close(d["phi_e"], phi) and close(d["flux_e"], phi) and close(d["flux_e_c"], 1e-9))
    check("E=q/(4*pi*eps0*r^2)=898.755", close(d["e"], 898.7551787368177), d["e"])

# 4. 平面波复振幅矢量与 S(t) 表达式
d = ok_data("平面波复振幅数组+表达式", "rf",
            {"op": "plane_wave", "f": 1e9, "er": 1, "mur": 1, "sigma": 0, "e0": 4}, warn=True)
if d:
    check("e_phasor 数组 E=x*4", len(d["e_phasor_v_m"]) == 3 and close(d["e_phasor_v_m"][0]["re"], 4.0))
    eta0 = 376.730313668
    check("h_phasor 数组 H=y*E0/eta0",
          close(d["h_phasor_v_m"][1]["re"], 4.0 / eta0, rel=1e-5), d["h_phasor_v_m"][1]["re"])
    check("complex_amplitude_expr 含 e/h", set(d["complex_amplitude_expr"]) == {"e", "h"})
    check("e_phasor_expr 含 exp", "e^" in d["e_phasor_expr"])
    check("s_instant_expr 含 cos", "cos" in d["s_instant_expr"] and "z" in d["s_instant_expr"],
          d["s_instant_expr"])
d = ok_data("平面波无 e0 仍给表达式", "rf", {"op": "plane_wave", "f": 1e9}, warn=True)
if d:
    check("无 e0 数值数组为 None", d.get("e_phasor_v_m") is None and d.get("h_phasor_v_m") is None)
    check("无 e0 表达式仍输出", bool(d.get("e_phasor_expr")) and bool(d.get("s_instant_expr")))

# 5. 垂直入射：入射/反射/总场复振幅，PEC 与非 PEC 符号
d = ok_data("PEC 垂直入射入射/反射/总场", "rf",
            {"op": "normal_incidence", "e0": 5, "omega_rad_s": 1e9,
             "beta_rad_m": 1e9 / 299792458.0, "pec": True}, warn=True)
if d:
    eta0 = 376.730313668
    check("入射 H=-x*E0/eta0", close(d["incident_h_phasor_v_m"][0]["re"], -5 / eta0, rel=1e-5))
    check("反射 E=Gamma*E0*y=-5y", close(d["reflected_e_phasor_v_m"][1]["re"], -5.0))
    check("总 H(0)=-x*2E0/eta0", close(d["h_phasor_v_m"][0]["re"], -10 / eta0, rel=1e-5))
    check("反射波表达式含 Gamma", "Γ" in d["reflected_wave_expr"]["e"])
    check("PEC S(t) 含 sin(2βz)",
          "sin(2βz)" in d["s_instant_expr"] and "sin(2ωt)" in d["s_instant_expr"],
          d["s_instant_expr"])
    check("standing_wave 内含复振幅表达式",
          "e_phasor_expr" in d["standing_wave"] and "s_instant_expr" in d["standing_wave"])
d = ok_data("非 PEC er2=4 Gamma=+1/3", "rf",
            {"op": "normal_incidence", "e0": 5, "er1": 1, "er2": 4,
             "mur1": 1, "mur2": 1, "omega_rad_s": 1e9, "beta_rad_m": 1e9 / 299792458.0, "pec": False}, warn=True)
if d:
    check("Gamma=(eta2-eta1)/(eta2+eta1)=1/3", close(d["gamma_mag"], 1 / 3), d["gamma_mag"])
    check("非 PEC H_total 表达式用 -Gamma", "−Γ" in d["h_phasor_expr"], d["h_phasor_expr"])

# 6. 知识库检索：别名与整词加权
def lookup(q):
    out = run("concept", {"op": "knowledge_lookup", "query": q, "course": "em", "top_k": 3})
    return out.get("data") if out.get("ok") else None
d = lookup("什么是色散效应")
check("色散效应首条命中", bool(d) and d["hits"][0]["id"] == "em.base.ch06.s03e03",
      d["hits"][0]["id"] if d else "err")
d = lookup("什么是特性阻抗")
check("特性阻抗首条命中公式条目", bool(d) and d["hits"][0]["id"] == "em.base.ch07.s01e02",
      d["hits"][0]["id"] if d else "err")

print("\nCHECKS=%d FAILED=%d" % (CHECKS, len(FAILURES)))
if FAILURES:
    print("FAILED:", ", ".join(FAILURES))
sys.exit(1 if FAILURES else 0)
