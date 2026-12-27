#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""M2 用例：semi.py 微电子内核（semiconductor 起，后续 op 逐个追加）。

断言锚点说明（断言与依据同源，不写"漂绿数字"）：
* 掺杂 ≫ ni 时多数载流子 = 净掺杂（解析结论，非拟合值）；
* 电阻率锚点对照教材标准电阻率曲线的量级区间（Si ND=1e15 → ρ≈4.6 Ω·cm 附近；
  Ge NA≈9e16 → ρ≈0.036 Ω·cm 附近；半绝缘 GaAs ρ 为 1e8 Ω·cm 量级）；
* 期望值凡能从 constants 模块同源现算的（如 ni、L=√(Dτ)）一律现算，不写死孤立数字。
"""
import json
import math
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ROOT = os.path.dirname(HERE)
SCRIPTS = os.path.join(ROOT, "scripts")
sys.path.insert(0, SCRIPTS)

import semi  # noqa: E402
import constants as domain_constants  # noqa: E402

failures = []
checks = 0


def check(name, ok, note=""):
    global checks
    checks += 1
    print("%-64s %s%s" % (name, "PASS" if ok else "FAIL", ("  " + note) if note else ""))
    if not ok:
        failures.append(name)


def run_op(spec):
    """跑一次 semi op：成功返回结果 dict，失败返回 {"ok": False, "error": ...}。"""
    try:
        return semi.dispatch(dict(spec))
    except semi.SpecError as exc:
        return {"ok": False, "error": str(exc)}
    except Exception as exc:
        return {"ok": False, "error": "非 SpecError 异常 %s: %s" % (type(exc).__name__, exc)}


def failed_checks(result):
    return [item for item in result.get("checks", []) if not item["pass"]]


def main():
    mat_si = domain_constants.MATERIALS["Si"]
    mat_ge = domain_constants.MATERIALS["Ge"]

    # ------------------------------------------------------------------
    # 1) 教材真题级：Si n型，ND=1e15 @300K（刘恩科/电阻率曲线锚点 ρ≈4.6 Ω·cm）
    # ------------------------------------------------------------------
    result = run_op({"op": "semiconductor", "material": "Si", "T": 300,
                     "na": 0, "nd": 1e15, "tn": 1e-6, "tp": 1e-6})
    data = result.get("data") or {}
    ni_si = domain_constants._ni_T(mat_si, 300.0)
    n0 = data.get("n0_cm3")
    p0 = data.get("p0_cm3")
    rho = data.get("rho_ohm_cm")
    ef = data.get("ef_minus_ei_ev")
    ok = (result.get("ok") and data.get("type") == "n型"
          and n0 is not None and abs(n0 - 1e15) <= 1e-6 * 1e15
          and p0 is not None and 2.1e5 <= p0 <= 2.4e5  # 刘恩科 ni=1.5e10 → p0=2.25e5
          and rho is not None and 4.5 <= rho <= 5.2
          and ef is not None and 0.27 <= ef <= 0.31)
    check("Si ND=1e15：n0≈ND、p0=ni²/n0、ρ≈4.8 Ω·cm、EF−Ei≈0.287 eV", ok,
          "n0=%r p0=%r rho=%r ef=%r" % (n0, p0, rho, ef))
    ok = result.get("ok") and not failed_checks(result)
    check("Si ND=1e15：全部复核通过（电中性/质量作用/σ双路径/低注入）", ok,
          "；".join(item["name"] for item in failed_checks(result)))
    l_n = data.get("l_n_cm")
    mun_used = data.get("mun_cm2_vs") or domain_constants._mun_T(mat_si, 300.0)
    d_n = mun_used * domain_constants.kT_volt(300.0)
    l_expected = math.sqrt(d_n * 1e-6)
    ok = l_n is not None and abs(l_n - l_expected) <= 1e-9 * l_expected
    check("L_n = √(D_n·τ_n)（与 μ·kT/q 同源现算）", ok,
          "l_n=%r 期望=%.6g" % (l_n, l_expected))

    # ------------------------------------------------------------------
    # 2) 教材真题级：Ge p型补偿，NA=1e17 / ND=1e16 @300K
    # ------------------------------------------------------------------
    result = run_op({"op": "semiconductor", "material": "Ge", "T": 300,
                     "na": 1e17, "nd": 1e16})
    data = result.get("data") or {}
    p0 = data.get("p0_cm3")
    n0 = data.get("n0_cm3")
    rho = data.get("rho_ohm_cm")
    ef = data.get("ef_minus_ei_ev")
    ni_ge = data.get("ni_cm3") or domain_constants._ni_T(mat_ge, 300.0)
    n0_expected = ni_ge * ni_ge / 9.0e16
    ok = (result.get("ok") and data.get("type") == "p型"
          and p0 is not None and 8.9e16 <= p0 <= 9.1e16
          and n0 is not None and abs(n0 - n0_expected) <= 1e-6 * n0_expected
          and rho is not None and 0.030 <= rho <= 0.045
          and ef is not None and -0.235 <= ef <= -0.205)
    check("Ge NA=1e17/ND=1e16：p0≈9e16、ρ≈0.0365 Ω·cm、EF−Ei≈−0.214 eV（ni=2.3e13）", ok,
          "p0=%r n0=%r(期望%.4g) rho=%r ef=%r" % (p0, n0, n0_expected, rho, ef))

    # ------------------------------------------------------------------
    # 3) 教材真题级：GaAs 本征（半绝缘量级 ρ~1e8 Ω·cm）
    # ------------------------------------------------------------------
    result = run_op({"op": "semiconductor", "material": "GaAs", "T": 300})
    data = result.get("data") or {}
    ni_gaas = domain_constants._ni_T(domain_constants.MATERIALS["GaAs"], 300.0)
    ok = (result.get("ok") and data.get("type") == "本征"
          and abs(data.get("n0_cm3", 0) - ni_gaas) <= 1e-12 * ni_gaas
          and abs(data.get("p0_cm3", 0) - ni_gaas) <= 1e-12 * ni_gaas
          and abs(data.get("ef_minus_ei_ev", 1)) <= 1e-12
          and 1e7 <= data.get("rho_ohm_cm", 0) <= 1e10)
    check("GaAs 本征：n0=p0=ni、EF−Ei=0、ρ 为半绝缘 1e8 Ω·cm 量级", ok,
          "n0=%r rho=%r" % (data.get("n0_cm3"), data.get("rho_ohm_cm")))

    # ------------------------------------------------------------------
    # 4) 退化边界：可读 SpecError，不抛 TypeError
    # ------------------------------------------------------------------
    result = run_op({"op": "semiconductor", "material": "Si", "nd": -5})
    ok = (not result.get("ok")) and ("≥ 0" in result.get("error", "") or "na/nd" in result.get("error", ""))
    check("负掺杂给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "semiconductor", "material": "Si", "T": 0, "nd": 1e15})
    ok = (not result.get("ok")) and ("T" in result.get("error", ""))
    check("T=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "semiconductor", "material": "SiO2", "nd": 1e15})
    ok = (not result.get("ok")) and ("绝缘" in result.get("error", "") or "能带" in result.get("error", ""))
    check("绝缘体材料给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "semiconductor", "material": "Si", "nd": "abc"})
    ok = (not result.get("ok")) and ("必须是数字" in result.get("error", ""))
    check("非数字掺杂给可读错误", ok, result.get("error", "")[:90])

    # ------------------------------------------------------------------
    # 5) 哨兵：简并 + 重掺杂迁移率
    # ------------------------------------------------------------------
    result = run_op({"op": "semiconductor", "material": "Si", "nd": 1e20})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("简并" in item for item in warns)
    check("Si ND=1e20 触发简并哨兵（Boltzmann 不适用）", ok, "；".join(warns)[:90])
    result = run_op({"op": "semiconductor", "material": "Si", "nd": 1e18})
    ok = result.get("ok") and "doping" in str(result.get("data", {}).get("mobility_model", ""))
    check("Si ND=1e18 默认启用 Caughey–Thomas 掺杂迁移率（μn≈330）", ok,
          str(result.get("data", {}).get("mobility_model")) + " μn=%.1f" % result.get("data", {}).get("mun_cm2_vs", 0))
    result = run_op({"op": "semiconductor", "material": "Si", "nd": 1e18, "mobility_model": "constant"})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("重掺杂" in item for item in warns)
    check("mobility_model=constant + ND=1e18 触发重掺杂迁移率哨兵", ok, "；".join(warns)[:90])
    result = run_op({"op": "semiconductor", "material": "Si", "nd": 1e15, "tn": 0})
    ok = (not result.get("ok")) and ("tn" in result.get("error", "") or "tp" in result.get("error", ""))
    check("tn=0 给可读错误（寿命必须为正）", ok, result.get("error", "")[:90])

    # ------------------------------------------------------------------
    # 6) M2-2 pn_junction：突变 PN 结（教材锚点：Si 1e17/1e16 Vbi≈0.80 V、W≈0.34 μm、BV≈60 V）
    # ------------------------------------------------------------------
    result = run_op({"op": "pn_junction", "material": "Si", "T": 300,
                     "na": 1e17, "nd": 1e16, "vr": 0, "area": 1e-4})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and data.get("vbi_v") is not None and 0.75 <= data["vbi_v"] <= 0.85
          and data.get("w_um") is not None and 0.28 <= data["w_um"] <= 0.42
          and data.get("cj_f") is not None and 2.4e-12 <= data["cj_f"] <= 4.0e-12
          and data.get("bv_est_v") is not None and 50 <= data["bv_est_v"] <= 78)
    check("Si 1e17/1e16：Vbi≈0.80 V、W≈0.34 μm、Cj≈3.1 pF、BV≈62 V", ok,
          "vbi=%r w_um=%r cj=%r bv=%r" % (data.get("vbi_v"), data.get("w_um"),
                                          data.get("cj_f"), data.get("bv_est_v")))
    ok = result.get("ok") and not failed_checks(result)
    check("pn_junction：全部复核通过（Vbi 两路/电荷平衡/Cj 数值微分）", ok,
          "；".join(item["name"] for item in failed_checks(result)))
    xn = data.get("xn_cm"); xp = data.get("xp_cm")
    ok = xn and xp and abs(xn / xp - 10.0) <= 1e-9
    check("单边突变 xn/xp = Na/Nd = 10（电荷平衡的几何含义）", ok, "xn=%r xp=%r" % (xn, xp))

    result = run_op({"op": "pn_junction", "material": "Si", "T": 300,
                     "na": 1e17, "nd": 1e16, "vr": 10, "area": 1e-4})
    data10 = result.get("data") or {}
    data0 = data
    if result.get("ok"):
        ratio = data10["cj_f"] / data0["cj_f"]
        expected = math.sqrt(data10["vbi_v"] / (data10["vbi_v"] + 10.0))
        ok = abs(ratio - expected) <= 1e-9 * expected
    else:
        ok = False
    check("反偏 10 V：Cj(VR)/Cj0 = √(Vbi/(Vbi+VR))（耗尽电容律）", ok,
          "ratio=%r" % (data10.get("cj_f", 0) / data.get("cj_f", 1) if result.get("ok") else None))

    result = run_op({"op": "pn_junction", "material": "GaAs", "T": 300,
                     "na": 5e16, "nd": 5e16, "vr": 0})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and data.get("vbi_v") is not None and 1.15 <= data["vbi_v"] <= 1.32
          and data.get("w_um") is not None and 0.20 <= data["w_um"] <= 0.34)
    check("GaAs 对称结 5e16/5e16：Vbi≈1.24 V、W≈0.27 μm", ok,
          "vbi=%r w_um=%r" % (data.get("vbi_v"), data.get("w_um")))

    result = run_op({"op": "pn_junction", "material": "SiO2", "na": 1e17, "nd": 1e16})
    ok = (not result.get("ok")) and ("能带" in result.get("error", "") or "绝缘" in result.get("error", ""))
    check("绝缘体材料给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "pn_junction", "material": "Si", "na": 0, "nd": 1e16})
    ok = (not result.get("ok")) and ("na" in result.get("error", ""))
    check("na=0 给可读错误（PN 结两侧都必须 >0）", ok, result.get("error", "")[:90])
    result = run_op({"op": "pn_junction", "material": "Si", "na": 1e17, "nd": 1e16, "vr": -1})
    ok = (not result.get("ok")) and ("vr" in result.get("error", ""))
    check("vr<0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "pn_junction", "material": "Si", "na": 1e17, "nd": 1e16,
                     "vr": 20, "area": 1e-4})
    data = result.get("data") or {}
    ok = result.get("ok") and not failed_checks(result)
    check("vr=20 V（> Vbi）：反偏下公式照常成立且复核全过", ok,
          "；".join(item["name"] for item in failed_checks(result)) or "w_um=%r" % data.get("w_um"))

    result = run_op({"op": "pn_junction", "material": "Si", "na": 1e19, "nd": 1e18})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("齐纳" in item for item in warns)
    check("重掺杂触发齐纳提示（雪崩经验式只盖雪崩）", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 7) M2-3 mos_cap：MOS 电容（教材锚点：tox=50nm/Na=1e16 → Cox≈6.9e-8 F/cm²、
    #     Vth≈0.54 V（Vfb=-0.9）、γ≈0.83；体偏置 1 V 时 ΔVth≈1.4 V）
    # ------------------------------------------------------------------
    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16, "vfb": -0.9, "vsb": 0})
    data = result.get("data") or {}
    cox_expected = 3.9 * domain_constants.PHYS["eps0"] * 1e-2 / (50e-7)
    ok = (result.get("ok")
          and abs(data.get("cox_f_cm2", 0) - cox_expected) <= 1e-12 * cox_expected
          and abs(data.get("cox_fF_um2", 0) - cox_expected * 1e7) <= 1e-9 * cox_expected * 1e7
          and data.get("gamma_v05") is not None and 0.78 <= data["gamma_v05"] <= 0.89
          and data.get("vth_v") is not None and 0.40 <= data["vth_v"] <= 0.70
          and data.get("wd_max_um") is not None and 0.25 <= data["wd_max_um"] <= 0.38)
    check("nmos tox=50nm Na=1e16：Cox≈6.9e-8 F/cm²、γ≈0.83、Vth≈0.54 V、Wdmax≈0.31 μm", ok,
          "cox=%r gamma=%r vth=%r wd=%r" % (data.get("cox_f_cm2"), data.get("gamma_v05"),
                                            data.get("vth_v"), data.get("wd_max_um")))
    ok = result.get("ok") and not failed_checks(result)
    check("mos_cap：全部复核通过（Vth 两式 + exact Poisson 阈值自洽）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16, "vfb": -0.9, "vsb": 1.0})
    data1 = result.get("data") or {}
    ok = result.get("ok") and data1.get("vth_v") is not None and 1.80 <= data1["vth_v"] <= 2.05
    check("体效应：vsb=1 V → Vth≈1.93 V（ΔVth≈1.4 V）", ok, "vth=%r" % data1.get("vth_v"))

    result = run_op({"op": "mos_cap", "tox_nm": 50, "nd": 1e16, "vfb": 0.9,
                     "vsb": 0, "polarity": "pmos"})
    data = result.get("data") or {}
    ok = result.get("ok") and data.get("vth_v") is not None and -0.70 <= data["vth_v"] <= -0.40
    check("pmos 镜像：Vth≈−0.54 V（n 型衬底 nd=1e16）", ok, "vth=%r" % data.get("vth_v"))

    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16, "vfb": -0.9, "vg": -2.0})
    ok = result.get("ok") and "积累" in (result.get("data") or {}).get("region_at_vg", "")
    check("C-V 分区：vg=−2 V（<Vfb）→ 积累", ok,
          str((result.get("data") or {}).get("region_at_vg")))
    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16, "vfb": -0.9, "vg": 2.0})
    ok = result.get("ok") and "强反型" in (result.get("data") or {}).get("region_at_vg", "")
    check("C-V 分区：vg=2 V（>Vth）→ 强反型", ok,
          str((result.get("data") or {}).get("region_at_vg")))

    result = run_op({"op": "mos_cap", "tox_nm": 0, "na": 1e16, "vfb": -0.9})
    ok = (not result.get("ok")) and ("tox" in result.get("error", ""))
    check("tox=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16})
    ok = (not result.get("ok")) and ("vfb" in result.get("error", ""))
    check("缺 vfb 给可读错误（不替你猜功函数差）", ok, result.get("error", "")[:90])
    result = run_op({"op": "mos_cap", "tox_nm": 50, "na": 1e16, "vfb": -0.9, "vsb": -1})
    ok = (not result.get("ok")) and ("vsb" in result.get("error", ""))
    check("vsb<0 给可读错误（正偏体效应暂不支持）", ok, result.get("error", "")[:90])
    result = run_op({"op": "mos_cap", "tox_nm": 500, "na": 1e16, "vfb": -0.9})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("tox" in item for item in warns)
    check("tox=500 nm 触发量级哨兵", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 8) M2-4 oxidation：Deal-Grove（锚点：干氧 1000°C(100) 1h→0.039 μm、2h→0.070 μm；
    #     湿氧 1000°C(111) 1h→0.449 μm；系数已对照 Deal & Grove 1965 原表）
    # ------------------------------------------------------------------
    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry",
                     "orientation": "100", "time_hr": 2})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("thickness_um") is not None
          and 0.065 <= data["thickness_um"] <= 0.075)
    check("干氧 1000°C(100) 2h → ≈0.070 μm（教材曲线锚点）", ok,
          "x=%r nm" % data.get("thickness_nm"))
    ok = result.get("ok") and not failed_checks(result)
    check("oxidation：全部复核通过（回代+干湿系数自洽）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "wet",
                     "orientation": "111", "time_hr": 1})
    data_w = result.get("data") or {}
    ok = (result.get("ok") and data_w.get("thickness_um") is not None
          and 0.42 <= data_w["thickness_um"] <= 0.48)
    check("湿氧 1000°C(111) 1h → ≈0.449 μm（快于干氧且快于(100)）", ok,
          "x=%r nm" % data_w.get("thickness_nm"))

    result = run_op({"op": "oxidation", "t_c": 1100, "atmosphere": "dry",
                     "orientation": "100", "target_nm": 100})
    data = result.get("data") or {}
    ok = result.get("ok") and data.get("time_hr") is not None and 0.95 <= data["time_hr"] <= 1.06
    check("反解：1100°C 干氧(100) 长 100 nm 需 ≈1.01 h", ok, "t=%r h" % data.get("time_hr"))

    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry",
                     "orientation": "100", "time_hr": 1, "initial_nm": 50})
    data = result.get("data") or {}
    ok = result.get("ok") and data.get("thickness_um") is not None and 0.075 <= data["thickness_um"] <= 0.085
    check("含 50 nm 初始层：1h 后 ≈0.080 μm（τ 折算）", ok, "x=%r" % data.get("thickness_um"))

    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry",
                     "orientation": "100", "time_hr": 2, "target_nm": 100})
    ok = (not result.get("ok")) and ("二选一" in result.get("error", ""))
    check("time 与 target 同给给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "steam", "orientation": "100", "time_hr": 1})
    ok = (not result.get("ok")) and ("dry" in result.get("error", ""))
    check("未知气氛给可读错误（列出 dry/wet）", ok, result.get("error", "")[:90])
    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry", "orientation": "110", "time_hr": 1})
    ok = (not result.get("ok")) and ("orientation" in result.get("error", ""))
    check("未知晶向给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry", "orientation": "100",
                     "target_nm": 10, "initial_nm": 50})
    ok = (not result.get("ok")) and ("还薄" in result.get("error", ""))
    check("目标比初始层薄给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "oxidation", "t_c": 600, "atmosphere": "dry", "orientation": "100", "time_hr": 1})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("温度哨兵" in item for item in warns)
    check("600°C 触发温度哨兵（模型适用区间外）", ok, "；".join(warns)[:90])
    result = run_op({"op": "oxidation", "t_c": 1000, "atmosphere": "dry", "orientation": "100", "time_hr": 0.01})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("薄氧" in item for item in warns)
    check("干氧薄氧 <25 nm 触发 Massoud 提示", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 9) M2-5 diffusion：预淀积 erfc / 再分布 Gaussian（结构锚点：xj 回代 C=cb、
    #     剂量数值积分 vs 解析；教材级参数链：预淀积 1e20/1e-12/60min → 推进 1e-13/120min）
    # ------------------------------------------------------------------
    result = run_op({"op": "diffusion", "mode": "predep", "cs": 1e20, "d": 1e-12,
                     "t_min": 60, "cb": 1e16})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("xj_um") is not None and 2.9 <= data["xj_um"] <= 3.4
          and data.get("q_dose_cm2") is not None and 6.4e15 <= data["q_dose_cm2"] <= 7.1e15)
    check("预淀积 Cs=1e20/D=1e-12/60min：xj≈3.15 μm、Q≈6.77e15 cm⁻²", ok,
          "xj=%r q=%r" % (data.get("xj_um"), data.get("q_dose_cm2")))
    ok = result.get("ok") and not failed_checks(result)
    check("diffusion 预淀积：全部复核通过（剂量积分+结深回代）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    q_dose = (result.get("data") or {}).get("q_dose_cm2") or 6.77e15
    result = run_op({"op": "diffusion", "mode": "drivein", "q": q_dose, "d": 1e-13,
                     "t_min": 120, "cb": 1e16})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("xj_um") is not None and 1.55 <= data["xj_um"] <= 1.78
          and data.get("np_peak_cm3") is not None and 1.3e20 <= data["np_peak_cm3"] <= 1.55e20)
    check("再分布 Q=6.77e15/D=1e-13/120min：xj≈1.66 μm、峰值≈1.42e20", ok,
          "xj=%r np=%r" % (data.get("xj_um"), data.get("np_peak_cm3")))

    result = run_op({"op": "diffusion", "mode": "predep", "cs": 1e20, "d0": 0.76,
                     "ea_ev": 3.46, "t_c": 1000, "t_min": 60, "cb": 1e16})
    data = result.get("data") or {}
    kt_ev = domain_constants.PHYS["k"] / domain_constants.PHYS["q"] * 1273.15
    d_expected = 0.76 * math.exp(-3.46 / kt_ev)
    # erfc⁻¹(cb/cs)：对 math.erfc 独立二分（op 内部是对 x 上的分布求根，两者互检）
    lo_u, hi_u = 0.0, 6.0
    for _ in range(100):
        mid_u = 0.5 * (lo_u + hi_u)
        if math.erfc(mid_u) > 1e16 / 1e20:
            lo_u = mid_u
        else:
            hi_u = mid_u
    xj_expected = 2.0 * math.sqrt(d_expected * 3600.0) * 0.5 * (lo_u + hi_u)
    ok = (result.get("ok") and abs(data.get("d_cm2_s", 0) - d_expected) <= 1e-12 * d_expected
          and data.get("xj_um") is not None
          and abs(data["xj_um"] - xj_expected * 1e4) / (xj_expected * 1e4) < 0.01)
    check("Arrhenius：B 1000°C → D≈1.5e-14 cm²/s、xj≈0.41 μm（与独立 erfc⁻¹ 同源）", ok,
          "d=%r 期望=%.4g；xj=%r 期望=%.4g" % (data.get("d_cm2_s"), d_expected,
                                              data.get("xj_um"), xj_expected * 1e4))

    result = run_op({"op": "diffusion", "mode": "drivein", "q": 1e10, "d": 1e-13,
                     "t_min": 120, "cb": 1e16})
    ok = (not result.get("ok")) and ("峰值" in result.get("error", ""))
    check("推进过头（峰值低于本底）给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "diffusion", "mode": "predep", "cs": 1e14, "d": 1e-12,
                     "t_min": 60, "cb": 1e16})
    ok = (not result.get("ok")) and ("cb" in result.get("error", ""))
    check("cb ≥ cs 给可读错误（不会形成结）", ok, result.get("error", "")[:90])
    result = run_op({"op": "diffusion", "mode": "wrong", "d": 1e-12, "t_min": 60, "cb": 1e16})
    ok = (not result.get("ok")) and ("predep" in result.get("error", ""))
    check("未知 mode 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "diffusion", "mode": "predep", "cs": 1e20, "d": 1e-12,
                     "t_min": 600, "cb": 1e12})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("结深" in item for item in warns)
    check("结深超窗触发量级哨兵", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 10) M2-6 implant：离子注入 Gaussian 近似（结构锚点：np=dose/(√2π·ΔRp)、
    #     xj=Rp±ΔRp·√(2ln(np/cb)) 回代、剂量积分守恒）
    # ------------------------------------------------------------------
    result = run_op({"op": "implant", "rp_um": 0.2, "drp_um": 0.06, "dose": 1e14, "cb": 1e16})
    data = result.get("data") or {}
    np_expected = 1e14 / (math.sqrt(2.0 * math.pi) * 6e-6)  # 0.06 μm = 6e-6 cm
    xj_deep_expected = 0.2 + 0.06 * math.sqrt(2.0 * math.log(np_expected / 1e16))
    ok = (result.get("ok")
          and abs(data.get("np_peak_cm3", 0) - np_expected) <= 1e-9 * np_expected
          and data.get("xj_deep_um") is not None
          and abs(data["xj_deep_um"] - xj_deep_expected) <= 1e-9 * xj_deep_expected
          and data.get("xj_shallow_um") is None)  # 偏移 > Rp：浅侧结在表面外，不存在
    check("注入：dose=1e14/Rp=0.2/ΔRp=0.06 → np≈6.65e18、xj深≈0.507 μm、浅侧无结", ok,
          "np=%r xj深=%r xj浅=%r" % (data.get("np_peak_cm3"), data.get("xj_deep_um"),
                                     data.get("xj_shallow_um")))
    ok = result.get("ok") and not failed_checks(result)
    check("implant：全部复核通过（剂量积分含表面截断 + 双侧结深回代）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "implant", "rp_um": 1.0, "drp_um": 0.1, "dose": 1e13, "cb": 1e15})
    data = result.get("data") or {}
    ok = result.get("ok") and data.get("xj_deep_um") is not None and 1.33 <= data["xj_deep_um"] <= 1.36
    check("深注入：Rp=1.0/ΔRp=0.1 → xj深≈1.346 μm（全高斯分支）", ok, "xj深=%r" % data.get("xj_deep_um"))

    result = run_op({"op": "implant", "rp_um": 0.2, "drp_um": 0.06, "dose": 1e11, "cb": 1e16})
    ok = (not result.get("ok")) and ("峰值" in result.get("error", ""))
    check("峰值低于本底给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "implant", "drp_um": 0.06, "dose": 1e14})
    ok = (not result.get("ok")) and ("rp_um" in result.get("error", ""))
    check("缺 Rp 给可读错误（不编 LSS 表）", ok, result.get("error", "")[:90])
    result = run_op({"op": "implant", "rp_um": 0.05, "drp_um": 0.0001, "dose": 1e15})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("峰值浓度" in item for item in warns)
    check("超陡分布触发峰值浓度哨兵", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 11) M2-7 litho：Rayleigh 分辨率与焦深（锚点：i 线 365/0.6 → R≈371 nm、DOF≈507 nm；
    #     KrF 248/0.75/k1=0.5 → R≈165 nm；ArFi 193/1.35/k1=0.4 → R≈57 nm）
    # ------------------------------------------------------------------
    result = run_op({"op": "litho", "wavelength_nm": 365, "na": 0.6})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("resolution_nm") is not None
          and 365 <= data["resolution_nm"] <= 378
          and data.get("dof_nm") is not None and 500 <= data["dof_nm"] <= 514
          and "i 线" in str(data.get("source_hint")))
    check("i 线 365/0.6：R≈371 nm、DOF≈507 nm（Rayleigh 锚点）", ok,
          "R=%r DOF=%r" % (data.get("resolution_nm"), data.get("dof_nm")))
    ok = result.get("ok") and not failed_checks(result)
    check("litho：全部复核通过（λ 还原 + 尺度不变性）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "litho", "wavelength_nm": 248, "na": 0.75, "k1": 0.5})
    data = result.get("data") or {}
    ok = (result.get("ok") and 160 <= data.get("resolution_nm", 0) <= 170
          and 215 <= data.get("dof_nm", 0) <= 226)
    check("KrF 248/0.75/k1=0.5：R≈165 nm、DOF≈220 nm", ok,
          "R=%r DOF=%r" % (data.get("resolution_nm"), data.get("dof_nm")))

    result = run_op({"op": "litho", "wavelength_nm": 193, "na": 1.35, "k1": 0.4})
    data = result.get("data") or {}
    ok = (result.get("ok") and 54 <= data.get("resolution_nm", 0) <= 60
          and 50 <= data.get("dof_nm", 0) <= 56)
    check("ArFi 193/1.35/k1=0.4：R≈57 nm、DOF≈53 nm", ok,
          "R=%r DOF=%r" % (data.get("resolution_nm"), data.get("dof_nm")))

    result = run_op({"op": "litho", "wavelength_nm": 13.5, "na": 0.33, "k1": 0.4})
    data = result.get("data") or {}
    ok = result.get("ok") and 15.5 <= data.get("resolution_nm", 0) <= 17.2
    check("EUV 13.5/0.33：R≈16.4 nm", ok, "R=%r" % data.get("resolution_nm"))

    result = run_op({"op": "litho", "wavelength_nm": 193, "na": 0})
    ok = (not result.get("ok")) and ("na" in result.get("error", ""))
    check("NA=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "litho", "na": 0.75})
    ok = (not result.get("ok")) and ("wavelength_nm" in result.get("error", ""))
    check("缺波长给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "litho", "wavelength_nm": 193, "na": 1.45})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("浸没" in item for item in warns)
    check("NA>1.35 触发浸没提示", ok, "；".join(warns)[:90])
    result = run_op({"op": "litho", "wavelength_nm": 1000, "na": 0.5})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("波长" in item for item in warns)
    check("非常见波长触发量级哨兵", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 12) M2-8 mos_op：MOS 工作点（经典数字：kn=100 μA/V²、WL=10、Vov=1 →
    #     ID=0.5 mA、gm=1 mA/V、ro=200 kΩ（λ=0.01）、增益 200）
    # ------------------------------------------------------------------
    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 10, "vgs": 2, "vds": 3,
                     "vth": 1, "lambda": 0.01})
    data = result.get("data") or {}
    id_expected = 0.5e-3 * (1.0 + 0.01 * 3.0)  # 0.515 mA（含沟长调制）
    ro_expected = 1.0 / (0.01 * id_expected)
    # v1.8.0 F1：gm=∂Id/∂Vgs=knWL·Vov·(1+λVds)=2Id/Vov（旧锚点 1 mA/V 是 λ=0 闭式）；
    # 本征增益 = gm·ro = 2/(λVov) 教材恒等式（旧值 194.2 是 λ=0 gm 与 λ=0 ro 混搭）
    gm_expected = 1e-4 * 10 * 1.0 * (1.0 + 0.01 * 3.0)          # 1.03 mA/V
    gain_expected = 2.0 / (0.01 * 1.0)                          # 200（2/(λVov)）
    ok = (result.get("ok") and "饱和" in str(data.get("region"))
          and abs(data.get("id_a", 0) - id_expected) <= 1e-12 * id_expected
          and abs(data.get("gm_s", 0) - gm_expected) <= 1e-9 * gm_expected
          and abs(data.get("ro_ohm", 0) - ro_expected) <= 1e-9 * ro_expected
          and abs(data.get("intrinsic_gain", 0) - gain_expected) <= 1e-9 * gain_expected)
    check("nmos 饱和（含 λ）：ID=0.515 mA、gm=1.03 mA/V（F1）、ro≈194.2 kΩ、增益=200", ok,
          "id=%r gm=%r ro=%r gain=%r" % (data.get("id_a"), data.get("gm_s"),
                                         data.get("ro_ohm"), data.get("intrinsic_gain")))
    ok = result.get("ok") and not failed_checks(result)
    check("mos_op：全部复核通过（gm 双公式 + 边界连续性）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 10, "vgs": 2, "vds": 0.5, "vth": 1})
    data = result.get("data") or {}
    ok = (result.get("ok") and "三极管" in str(data.get("region"))
          and abs(data.get("id_a", 0) - 3.75e-4) <= 1e-9 * 3.75e-4
          and abs(data.get("gm_s", 0) - 5e-4) <= 1e-9 * 5e-4)
    check("三极管区 vds=0.5：ID=3.75e-4 A、gm=knWL·vds=0.5 mA/V", ok,
          "id=%r gm=%r" % (data.get("id_a"), data.get("gm_s")))

    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 10, "vgs": 0.5, "vds": 3, "vth": 1})
    data = result.get("data") or {}
    ok = result.get("ok") and "截止" in str(data.get("region")) and data.get("id_a") == 0.0
    check("截止区：vgs<vth → ID=0（亚阈不建模已声明）", ok, str(data.get("note"))[:60])

    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 10, "vgs": 2, "vds": 3,
                     "vth": 1, "lambda": 0.05, "polarity": "pmos"})
    data = result.get("data") or {}
    ok = result.get("ok") and abs(data.get("id_a", 0) - (-5.75e-4)) <= 1e-9 * 5.75e-4
    check("pmos（幅值约定）：λ=0.05 → ID=−0.575 mA（带符号）", ok, "id=%r" % data.get("id_a"))

    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 0, "vgs": 2, "vds": 3, "vth": 1})
    ok = (not result.get("ok")) and ("wl" in result.get("error", ""))
    check("W/L=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "mos_op", "kn": 1e-4, "wl": 10, "vgs": 2, "vds": -3, "vth": 1})
    ok = (not result.get("ok")) and ("幅值" in result.get("error", ""))
    check("负电压给可读错误（幅值约定）", ok, result.get("error", "")[:90])
    result = run_op({"op": "mos_op", "kn": 1.0, "wl": 10, "vgs": 2, "vds": 3, "vth": 1})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("kn" in item for item in warns)
    check("kn 超窗触发量级哨兵（μA/V² 与 A/V² 混写防护）", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 13) M2-9 current_mirror：电流镜（经典数字：I_ref=100 μA、kn=100 μA/V²、
    #     WL 10→20、λ=0 → 200 μA；λ=0.02/VDS_out=3 → 206 μA、误差 +3.0%）
    # ------------------------------------------------------------------
    result = run_op({"op": "current_mirror", "i_ref": 1e-4, "kn": 1e-4,
                     "wl_ref": 10, "wl_out": 20, "vth": 1, "lambda": 0})
    data = result.get("data") or {}
    ok = (result.get("ok") and abs(data.get("i_out_a", 0) - 2e-4) <= 1e-12 * 2e-4
          and abs(data.get("error_pct", 1)) <= 1e-9 and data.get("ro_ohm") is None)
    check("理想镜 λ=0：I_out 恰为 200 μA、误差 0", ok, "i_out=%r" % data.get("i_out_a"))
    ok = result.get("ok") and not failed_checks(result)
    check("current_mirror：全部复核通过（Vgs 回程 + λ=0 恒等式）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "current_mirror", "i_ref": 1e-4, "kn": 1e-4,
                     "wl_ref": 10, "wl_out": 20, "vth": 1, "lambda": 0.02, "vds_out": 3})
    data = result.get("data") or {}
    vov_ref = math.sqrt(2.0 * 1e-4 / (1e-4 * 10.0))
    i_expected = 2e-4 * (1.0 + 0.02 * 3.0) / (1.0 + 0.02 * (1.0 + vov_ref))
    ok = (result.get("ok") and abs(data.get("i_out_a", 0) - i_expected) <= 1e-12 * i_expected
          and 2.8 <= data.get("error_pct", 0) <= 3.3
          and 2.3e5 <= data.get("ro_ohm", 0) <= 2.6e5)
    check("λ=0.02/VDS_out=3：I_out≈206 μA、误差≈+3.0%、ro≈243 kΩ", ok,
          "i_out=%r err=%r ro=%r" % (data.get("i_out_a"), data.get("error_pct"), data.get("ro_ohm")))

    result = run_op({"op": "current_mirror", "i_ref": 1e-4, "kn": 1e-4,
                     "wl_ref": 10, "wl_out": 100, "vth": 1, "lambda": 0.1, "vds_out": 5})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("系统误差" in item for item in warns)
    check("λ 失配过大触发系统误差哨兵", ok, "；".join(warns)[:90])

    result = run_op({"op": "current_mirror", "i_ref": 1e-4, "kn": 1e-4,
                     "wl_ref": 10, "wl_out": 0, "vth": 1})
    ok = (not result.get("ok")) and ("wl_out" in result.get("error", ""))
    check("WL_out=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "current_mirror", "i_ref": 0, "kn": 1e-4,
                     "wl_ref": 10, "wl_out": 20, "vth": 1})
    ok = (not result.get("ok")) and ("i_ref" in result.get("error", ""))
    check("I_ref=0 给可读错误", ok, result.get("error", "")[:90])

    # ------------------------------------------------------------------
    # 14) M2-10 diff_pair：差分对（经典数字：ISS=200 μA、kn=100 μA/V²、WL=20 →
    #     Vov≈0.316 V、gm≈0.632 mA/V、λ=0.02 → ro=500 kΩ、Av≈316；ro_tail=1 MΩ → CMRR≈1265≈62 dB）
    # ------------------------------------------------------------------
    result = run_op({"op": "diff_pair", "iss": 2e-4, "kn": 1e-4, "wl": 20,
                     "vth": 1, "lambda": 0.02, "ro_tail": 1e6, "delta_vth": 0.005})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and abs(data.get("vov_v", 0) - math.sqrt(0.1)) <= 1e-9 * math.sqrt(0.1)
          and abs(data.get("gm_s", 0) - math.sqrt(4e-7)) <= 1e-9 * math.sqrt(4e-7)
          and abs(data.get("adm_vv", 0) - math.sqrt(4e-7) * 5e5) <= 1e-9 * (math.sqrt(4e-7) * 5e5)
          and 1200 <= data.get("cmrr_vv", 0) <= 1330
          and 61.5 <= data.get("cmrr_db", 0) <= 62.5
          and abs(data.get("vos_input_v", 0) - 0.005) <= 1e-12)
    check("差分对：Vov≈0.316、gm≈0.632 mA/V、Av≈316、CMRR≈1265（62 dB）、Vos=5 mV", ok,
          "vov=%r gm=%r adm=%r cmrr=%r" % (data.get("vov_v"), data.get("gm_s"),
                                           data.get("adm_vv"), data.get("cmrr_vv")))
    ok = result.get("ok") and not failed_checks(result)
    check("diff_pair：全部复核通过（尾电流守恒 + gm 双式 + 平方律回代）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "diff_pair", "iss": 2e-4, "kn": 1e-4, "wl": 20, "vth": 1, "lambda": 0})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("ro_ohm") is None and data.get("adm_vv") is None
          and data.get("cmrr_vv") is None)
    check("λ=0：ro/Adm/CMRR 如实为空（不猜）", ok, "ro=%r" % data.get("ro_ohm"))

    result = run_op({"op": "diff_pair", "iss": 0, "kn": 1e-4, "wl": 20, "vth": 1})
    ok = (not result.get("ok")) and ("iss" in result.get("error", ""))
    check("ISS=0 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "diff_pair", "iss": 1.0, "kn": 1e-4, "wl": 20, "vth": 1})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any(("哨兵" in item) for item in warns)
    check("尾电流过大触发量级哨兵（Vov 超窗先触发）", ok, "；".join(warns)[:90])

    # ------------------------------------------------------------------
    # 15) M2-11 opamp：两极点闭环稳定性（经典数字：A0=1e5、GBW=1 MHz、
    #     fp1=10 Hz、fp2=20 MHz → PM≈87.1°、ζ≈2.24、ts(1%)≈0.71 μs）
    # ------------------------------------------------------------------
    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 1e6, "fp1_hz": 10, "fp2_hz": 2e7})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and 86.0 <= data.get("pm_closed_deg", 0) <= 88.5
          and 0.98e6 <= data.get("fc_numeric_hz", 0) <= 1.02e6
          and 0.6e-6 <= data.get("ts_1pct_s", 0) <= 0.85e-6
          and "充足" in str(data.get("verdict")))
    check("经典补偿：PM≈87.1°、fc≈1 MHz、ts(1%)≈0.71 μs、裕度充足", ok,
          "pm=%r fc_num=%r ts=%r" % (data.get("pm_closed_deg"), data.get("fc_numeric_hz"),
                                      data.get("ts_1pct_s")))
    ok = result.get("ok") and not failed_checks(result)
    check("opamp：全部复核通过（数值扫频 vs 闭式）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "amplifier", "gbw_hz": 1e6, "fp1_hz": 1e3, "fp2_hz": 1e8})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and abs(data.get("a0_vv", 0) - 1000.0) <= 1e-9
          and data.get("a0_source") == "推导 GBW/fp1"
          and not failed_checks(result) and len(result.get("checks", [])) >= 3)
    check("opamp：只给 GBW/fp1/fp2 → a0 按 GBW/fp1=1000 推出、复核全绿 ≥3 条（Z-2 回归）",
          ok, "a0_vv=%r checks=%d red=%s" % (data.get("a0_vv"), len(result.get("checks", [])),
                                             failed_checks(result)))

    result = run_op({"op": "amplifier", "gbw_hz": 1e6, "fp1_hz": 1e3, "fp2_hz": 1e8, "a0": 1e5})
    ok = (result.get("ok") and failed_checks(result)
          and any("GBW 自洽" in item["name"] for item in failed_checks(result)))
    check("opamp：显式 a0 与 GBW 打架 → GBW 自洽复核变红（诊断能力保留，Z-2 回归）",
          ok, "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 1e6, "fp1_hz": 10, "fp2_hz": 1.2e6})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and 44.0 <= data.get("pm_closed_deg", 0) <= 52.0
          and 53.0 <= data.get("pm_numeric_deg", 0) <= 58.0
          and "一般" in str(data.get("verdict")))
    check("fp2 靠近（1.2 MHz）：闭式 PM≈50.2°、数值 PM≈55.5°（两路径差被量化）", ok,
          "pm闭=%r pm数=%r" % (data.get("pm_closed_deg"), data.get("pm_numeric_deg")))

    # A0·fp1=GBW 自洽；闭环后次极点与 GBW 同量级时，用数值穿越频率的 PM 判定
    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 1e6, "fp1_hz": 10, "fp2_hz": 0.5e6})
    warns = result.get("warnings", [])
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("pm_numeric_deg") is not None
          and data["pm_numeric_deg"] < 45.0 and any("稳定性警告" in item for item in warns))
    check("数值 PM<45° 触发稳定性警告（不再用失真的闭式 PM 误判）", ok,
          "pm_num=%r pm_closed=%r verdict=%r" % (data.get("pm_numeric_deg"),
                                                 data.get("pm_closed_deg"), data.get("verdict")))

    # 参数自洽（A0=1e6, fp1=10 → A0·fp1=GBW=1e7）；fp2=1MHz 时数值穿越 PM≈18°
    result = run_op({"op": "opamp", "a0": 1e6, "gbw_hz": 1e7, "fp1_hz": 10, "fp2_hz": 1e6})
    data = result.get("data") or {}
    ok = (result.get("ok")
          and 4.0 <= data.get("pm_closed_deg", 90) <= 8.0
          and 14.0 <= data.get("pm_numeric_deg", 0) <= 24.0
          and 55.0 <= data.get("overshoot_pct", 0) <= 66.0
          and 1.3e-6 <= data.get("ts_1pct_s", 0) <= 1.8e-6
          and ("接近不稳定" in str(data.get("verdict")) or "振铃" in str(data.get("verdict"))))
    check("次极点过低（自洽参数）：数值 PM≈18°、过冲≈60%、ts≈1.47 μs、判接近不稳定", ok,
          "pm闭=%r pm数=%r os=%r ts=%r 判=%r" % (data.get("pm_closed_deg"), data.get("pm_numeric_deg"),
                                                data.get("overshoot_pct"), data.get("ts_1pct_s"),
                                                data.get("verdict")))

    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 1e6, "fp1_hz": 10, "fp2_hz": 5})
    ok = (not result.get("ok")) and ("fp2" in result.get("error", ""))
    check("fp2≤fp1 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 1e6, "fp1_hz": 10, "fp2_hz": 2e7,
                     "beta": 1.5})
    ok = (not result.get("ok")) and ("beta" in result.get("error", ""))
    check("beta>1 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "opamp", "a0": 1e5, "gbw_hz": 5, "fp1_hz": 10, "fp2_hz": 2e7})
    ok = (not result.get("ok")) and ("GBW" in result.get("error", ""))
    check("GBW<fp1 给可读错误", ok, result.get("error", "")[:90])

    # ------------------------------------------------------------------
    # 16) M2-13 logic_effort：路径延时（锚点：FO4 g=1/p=1/h=4 → 5τ；
    #     3 级均匀 h=3 → 12τ 且 N*=log4(27)≈2.38 取整 3 为最优）
    # ------------------------------------------------------------------
    result = run_op({"op": "logic_effort", "stages": [{"g": 1, "p": 1, "h": 4}]})
    data = result.get("data") or {}
    ok = (result.get("ok") and abs(data.get("path_delay_tau", 0) - 5.0) <= 1e-12
          and abs(data.get("f_total", 0) - 4.0) <= 1e-12
          and abs(data.get("n_opt_real", 0) - 1.0) <= 1e-12)
    check("FO4 锚点：d=5τ、F=4、N*=1", ok, "d=%r F=%r N*=%r"
          % (data.get("path_delay_tau"), data.get("f_total"), data.get("n_opt_real")))
    ok = result.get("ok") and not failed_checks(result)
    check("logic_effort：全部复核通过（F 恒等式 + 均匀分级 d_min）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "logic_effort", "stages": [{"g": 1, "p": 1, "h": 3}] * 3,
                     "tau_s": 2e-11})
    data = result.get("data") or {}
    ok = (result.get("ok") and abs(data.get("path_delay_tau", 0) - 12.0) <= 1e-12
          and abs(data.get("path_delay_s", 0) - 12.0 * 2e-11) <= 1e-24
          and abs(data.get("n_opt_real", 0) - math.log(27) / math.log(4)) <= 1e-9)
    check("3 级均匀 h=3：d=12τ=240 ps、N*=log4(27)≈2.38", ok,
          "d=%r d_s=%r N*=%r" % (data.get("path_delay_tau"), data.get("path_delay_s"),
                                  data.get("n_opt_real")))

    result = run_op({"op": "logic_effort", "stages": [{"g": 4.0 / 3.0, "p": 2, "h": 2},
                                                      {"g": 4.0 / 3.0, "p": 2, "h": 2}]})
    data = result.get("data") or {}
    ok = result.get("ok") and abs(data.get("path_delay_tau", 0) - 2.0 * (4.0 / 3.0 * 2 + 2)) <= 1e-12
    check("nand2 两级：d=2×(4/3·2+2)=9.33τ", ok, "d=%r" % data.get("path_delay_tau"))

    result = run_op({"op": "logic_effort", "stages": [{"g": 1, "p": 1, "h": 150}]})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("远离常见窗" in item or "分级哨兵" in item for item in warns)
    check("h=150 触发量级/分级哨兵", ok, "；".join(warns)[:90])

    result = run_op({"op": "logic_effort", "stages": []})
    ok = (not result.get("ok")) and ("stages" in result.get("error", ""))
    check("空 stages 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "logic_effort", "stages": [{"g": 0, "p": 1, "h": 2}]})
    ok = (not result.get("ok")) and ("g" in result.get("error", ""))
    check("g=0 给可读错误", ok, result.get("error", "")[:90])

    # ------------------------------------------------------------------
    # 17) M2-14 power：数字功耗（教材数字：f=1 GHz、C=50 fF、Vdd=1 V、α=0.1、
    #     I_leak=1 μA → P_dyn=5 μW、P_static=1 μW；Rabaey：C=1 pF/2.5 V/500 MHz → 3.125 mW）
    # ------------------------------------------------------------------
    result = run_op({"op": "power", "f": 1e9, "c_load": 50e-15, "vdd": 1.0,
                     "alpha": 0.1, "i_leak": 1e-6})
    data = result.get("data") or {}
    ok = (result.get("ok") and abs(data.get("p_dyn_w", 0) - 5e-6) <= 1e-18
          and abs(data.get("p_static_w", 0) - 1e-6) <= 1e-18
          and abs(data.get("p_total_w", 0) - 6e-6) <= 1e-15
          and abs(data.get("e_cycle_j", 0) - 6e-15) <= 1e-27
          and abs(data.get("edp_j_s", 0) - 6e-24) <= 1e-33)
    check("功耗：P_dyn=5 μW、P_static=1 μW、E_cycle=6 fJ（含静态 1 fJ）、EDP=6e-24 J·s", ok,
          "pdyn=%r pstat=%r e=%r edp=%r" % (data.get("p_dyn_w"), data.get("p_static_w"),
                                            data.get("e_cycle_j"), data.get("edp_j_s")))
    ok = result.get("ok") and not failed_checks(result)
    check("power：全部复核通过（回代 + 线性缩放 + 充电能守恒）", ok,
          "；".join(item["name"] for item in failed_checks(result)))

    result = run_op({"op": "power", "f": 5e8, "c_load": 1e-12, "vdd": 2.5, "alpha": 1.0})
    data = result.get("data") or {}
    ok = result.get("ok") and abs(data.get("p_dyn_w", 0) - 3.125e-3) <= 1e-15
    check("Rabaey 锚点：C=1 pF/2.5 V/500 MHz → P_dyn=3.125 mW", ok, "pdyn=%r" % data.get("p_dyn_w"))

    result = run_op({"op": "power", "f": 0, "c_load": 1e-12, "vdd": 1.0, "i_leak": 1e-6})
    data = result.get("data") or {}
    ok = (result.get("ok") and data.get("p_dyn_w") == 0.0
          and abs(data.get("p_static_w", 0) - 1e-6) <= 1e-20)
    check("f=0：动态合法为 0、静态仍在", ok, "pdyn=%r pstat=%r" % (data.get("p_dyn_w"), data.get("p_static_w")))

    result = run_op({"op": "power", "f": 1e9, "c_load": -1e-12, "vdd": 1.0})
    ok = (not result.get("ok")) and ("≥ 0" in result.get("error", ""))
    check("负电容给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "power", "f": 1e9, "c_load": 1e-12, "vdd": 1.0, "alpha": 1.5})
    ok = (not result.get("ok")) and ("alpha" in result.get("error", ""))
    check("α>1 给可读错误", ok, result.get("error", "")[:90])
    result = run_op({"op": "power", "f": 1e9, "c_load": 2e-9, "vdd": 1.0})
    warns = result.get("warnings", [])
    ok = result.get("ok") and any("功耗" in item for item in warns)
    check("功耗 >1 W 触发量级哨兵", ok, "；".join(warns)[:90])

    print("\n%d 项检查，%d 项失败" % (checks, len(failures)))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
